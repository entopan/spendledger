from dataclasses import dataclass
from typing import Any

import httpx

from app.config import settings
from app.providers.base import (
    BankSyncProvider,
    ProviderAccount,
    ProviderInstitution,
    ProviderSyncBatch,
    ProviderTransaction,
)

PLAID_BASE_URLS = {
    "sandbox": "https://sandbox.plaid.com",
    "production": "https://production.plaid.com",
}

MULTI_PURPOSE_MERCHANTS = ("amazon", "amzn", "target", "walmart", "costco", "sam's club")


class PlaidAPIError(RuntimeError):
    """Structured error raised when Plaid returns a non-2xx response."""

    def __init__(
        self,
        message: str,
        error_code: str = "",
        error_type: str = "",
        status_code: int = 400,
    ) -> None:
        super().__init__(message)
        self.error_code = error_code
        self.error_type = error_type
        self.status_code = status_code


@dataclass
class PlaidLinkSessionStatus:
    state: str  # "pending" | "exited" | "completed"
    public_tokens: list[str]
    institution_name: str = ""
    institution_id: str = ""
    exit_message: str = ""


def _map_plaid_category(primary: str, detailed: str) -> str:
    """Map Plaid personal_finance_category (v1 & v2) to SpendLedger's 6 starter categories."""
    p = (primary or "").upper()
    d = (detailed or "").upper()

    if "GROCER" in d or p == "GROCERIES":
        return "Groceries"
    if p == "FOOD_AND_DRINK" or any(k in d for k in ("RESTAURANT", "COFFEE", "FAST_FOOD", "BAR", "BEER_WINE")):
        return "Restaurants"
    if p in ("TRAVEL", "TRANSPORTATION") and "GAS" not in d:
        return "Travel"
    if p in ("RENT_AND_UTILITIES", "HOME_IMPROVEMENT") or "RENT" in d or "MORTGAGE" in d:
        return "Home"
    if p == "GENERAL_MERCHANDISE" or "SUPERSTORE" in d or "ONLINE_MARKETPLACE" in d:
        return "Shopping"
    return "Other"


def _detect_channel(tx: dict[str, Any], account_type: str) -> str:
    haystack = " ".join(
        [
            str(tx.get("merchant_name") or ""),
            str(tx.get("name") or ""),
            str(tx.get("original_description") or ""),
            " ".join(str(cp.get("name") or "") for cp in (tx.get("counterparties") or [])),
        ]
    ).lower()

    if "zelle" in haystack:
        return "zelle"
    if "venmo" in haystack:
        return "venmo"
    if tx.get("check_number") or "check #" in haystack or "check paid" in haystack:
        return "check"

    plaid_channel = str(tx.get("payment_channel") or "").lower()
    if account_type == "credit":
        return "card"
    if plaid_channel in ("in store", "online"):
        return "card"
    return "ach" if account_type == "depository" else "other"


def _detect_is_transfer(tx: dict[str, Any], payment_channel: str, amount: float) -> bool:
    """Identify credit card bill payments, internal account transfers, and payroll/income inflows.

    Zelle/Venmo/Check outflows are treated as real spending (not hidden transfers).
    """
    pfc = tx.get("personal_finance_category") or {}
    primary = str(pfc.get("primary") or "").upper()
    detailed = str(pfc.get("detailed") or "").upper()

    # Payroll / interest / direct deposits (inflows) are not spending.
    if primary == "INCOME":
        return True

    # Credit card payments (both the checking outflow and the credit card inflow).
    if "CREDIT_CARD_PAYMENT" in detailed:
        return True

    # Incoming transfers or internal bank-to-bank transfers (unless P2P outflow).
    if primary == "TRANSFER_IN":
        return True
    if primary == "TRANSFER_OUT" and payment_channel not in ("zelle", "venmo", "check"):
        if "ACCOUNT_TRANSFER" in detailed or "SAVINGS" in detailed or "INVESTMENT" in detailed:
            return True

    # Large inflows on checking accounts that aren't card refunds.
    if amount < 0 and primary in ("TRANSFER_IN", "LOAN_PAYMENTS"):
        return True

    return False


def _map_confidence(tx: dict[str, Any], payment_channel: str) -> int:
    """Convert Plaid's confidence_level + merchant ambiguity into a 0..99 reliability score."""
    pfc = tx.get("personal_finance_category") or {}
    level = str(pfc.get("confidence_level") or "").upper()

    base = {
        "VERY_HIGH": 92,
        "HIGH": 82,
        "MEDIUM": 55,
        "LOW": 30,
    }.get(level, 25)

    # P2P (Zelle/Venmo) and paper checks rarely convey what was actually bought.
    if payment_channel in ("zelle", "venmo", "check"):
        return min(base, 25)

    # Multi-purpose stores (Amazon, Costco, Target, Walmart) often mix groceries/home/shopping.
    merchant_text = f"{tx.get('merchant_name') or ''} {tx.get('name') or ''}".lower()
    if any(m in merchant_text for m in MULTI_PURPOSE_MERCHANTS):
        return min(base, 48)

    return min(99, max(0, base))


class PlaidLiveProvider(BankSyncProvider):
    """Live Plaid Direct API client using Hosted Link and /transactions/sync.

    Uses PLAID-CLIENT-ID and PLAID-SECRET HTTP headers, avoids per-call paid endpoints
    (/transactions/refresh and /accounts/balance/get), and supports Update Mode so
    expired logins never burn extra Trial Plan Item slots.
    """

    provider_type = "plaid"

    def __init__(
        self,
        client_id: str | None = None,
        secret: str | None = None,
        env: str | None = None,
        http_client: httpx.Client | None = None,
    ) -> None:
        self.client_id = (client_id if client_id is not None else settings.plaid_client_id).strip()
        self.secret = (secret if secret is not None else settings.plaid_secret).strip()
        self.env = (env if env is not None else settings.plaid_env).strip().lower()
        self.base_url = PLAID_BASE_URLS.get(self.env, PLAID_BASE_URLS["sandbox"])
        self._external_client = http_client

    def _ensure_configured(self) -> None:
        if not self.client_id or not self.secret:
            raise PlaidAPIError(
                "Plaid credentials are not configured. Set SPENDING_PLAID_CLIENT_ID and SPENDING_PLAID_SECRET.",
                error_code="PLAID_NOT_CONFIGURED",
                status_code=503,
            )

    def _post(self, path: str, payload: dict[str, Any]) -> dict[str, Any]:
        self._ensure_configured()
        headers = {
            "Content-Type": "application/json",
            "PLAID-CLIENT-ID": self.client_id,
            "PLAID-SECRET": self.secret,
        }
        url = f"{self.base_url}{path}"
        if self._external_client is not None:
            resp = self._external_client.post(url, headers=headers, json=payload, timeout=25.0)
        else:
            with httpx.Client(timeout=25.0) as client:
                resp = client.post(url, headers=headers, json=payload)

        try:
            body = resp.json()
        except Exception:
            body = {}

        if resp.status_code >= 400:
            err_code = str(body.get("error_code") or "")
            err_type = str(body.get("error_type") or "")
            err_msg = str(
                body.get("display_message")
                or body.get("error_message")
                or f"Plaid request failed ({resp.status_code})"
            )
            raise PlaidAPIError(
                err_msg,
                error_code=err_code,
                error_type=err_type,
                status_code=resp.status_code,
            )
        return body

    # --- Hosted Link & Token Exchange ---

    def create_hosted_link_token(
        self,
        client_user_id: str = "spendledger-primary-user",
        access_token: str | None = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "user": {"client_user_id": client_user_id},
            "client_name": "SpendLedger",
            "country_codes": ["US"],
            "language": "en",
            "hosted_link": {"url_lifetime_seconds": 1800},
        }
        if access_token:
            # Update Mode: repairs an existing Item without consuming a Trial slot.
            payload["access_token"] = access_token
        else:
            payload["products"] = ["transactions"]
            payload["transactions"] = {"days_requested": settings.plaid_days_requested}

        data = self._post("/link/token/create", payload)
        return {
            "link_token": data["link_token"],
            "hosted_link_url": data.get("hosted_link_url") or "",
            "expiration": data.get("expiration"),
        }

    def get_link_session_status(self, link_token: str) -> PlaidLinkSessionStatus:
        data = self._post("/link/token/get", {"link_token": link_token})
        sessions = data.get("link_sessions") or []
        if not sessions:
            return PlaidLinkSessionStatus(state="pending", public_tokens=[])

        # Inspect the most recent session first.
        latest = sessions[-1]
        results = latest.get("results") or {}
        item_results = results.get("item_add_results") or []
        public_tokens: list[str] = []
        inst_name = ""
        inst_id = ""

        for item_res in item_results:
            pt = item_res.get("public_token")
            if pt:
                public_tokens.append(pt)
            inst = item_res.get("institution") or {}
            if inst.get("name") and not inst_name:
                inst_name = str(inst["name"])
            if inst.get("institution_id") and not inst_id:
                inst_id = str(inst["institution_id"])

        # Legacy fallback field on /link/token/get
        if not public_tokens and latest.get("on_success"):
            on_success = latest["on_success"]
            if on_success.get("public_token"):
                public_tokens.append(on_success["public_token"])
            meta = on_success.get("metadata") or {}
            inst = meta.get("institution") or {}
            inst_name = inst_name or str(inst.get("name") or "")
            inst_id = inst_id or str(inst.get("institution_id") or "")

        if public_tokens:
            return PlaidLinkSessionStatus(
                state="completed",
                public_tokens=public_tokens,
                institution_name=inst_name,
                institution_id=inst_id,
            )

        exit_info = results.get("exit") or latest.get("on_exit")
        if exit_info:
            err = exit_info.get("error") or {}
            msg = str(err.get("display_message") or err.get("error_message") or "Link session was canceled.")
            return PlaidLinkSessionStatus(state="exited", public_tokens=[], exit_message=msg)

        if latest.get("finished_at"):
            # Update-mode sessions finish cleanly without issuing a new public_token.
            return PlaidLinkSessionStatus(state="completed", public_tokens=[])

        return PlaidLinkSessionStatus(state="pending", public_tokens=[])

    def exchange_public_token(self, public_token: str) -> tuple[str, str]:
        data = self._post("/item/public_token/exchange", {"public_token": public_token})
        return str(data["access_token"]), str(data["item_id"])

    def create_sandbox_public_token(self, institution_id: str = "ins_109508") -> str:
        """Sandbox-only helper to create a test Item immediately without browser auth."""
        if self.env != "sandbox":
            raise PlaidAPIError(
                "Sandbox quick-link is only available when SPENDING_PLAID_ENV=sandbox.",
                error_code="SANDBOX_ONLY",
                status_code=400,
            )
        data = self._post(
            "/sandbox/public_token/create",
            {
                "institution_id": institution_id,
                "initial_products": ["transactions"],
            },
        )
        return str(data["public_token"])

    def remove_item(self, access_token: str) -> None:
        if not access_token:
            return
        self._post("/item/remove", {"access_token": access_token})

    def get_item_accounts(
        self,
        access_token: str,
        fallback_institution_name: str = "",
    ) -> tuple[str, str, list[ProviderAccount]]:
        """Fetch accounts using /accounts/get (cached balance; $0 per-call fee)."""
        data = self._post("/accounts/get", {"access_token": access_token})
        item = data.get("item") or {}
        inst_id = str(item.get("institution_id") or "plaid_unknown")
        inst_name = fallback_institution_name

        if not inst_name and inst_id and inst_id != "plaid_unknown":
            try:
                inst_resp = self._post(
                    "/institutions/get_by_id",
                    {"institution_id": inst_id, "country_codes": ["US"]},
                )
                inst_name = str((inst_resp.get("institution") or {}).get("name") or "")
            except PlaidAPIError:
                inst_name = ""
        if not inst_name:
            inst_name = "Linked Bank"

        accounts: list[ProviderAccount] = []
        for acc in data.get("accounts") or []:
            raw_type = str(acc.get("type") or "").lower()
            if raw_type not in ("credit", "depository"):
                continue
            balances = acc.get("balances") or {}
            bal = balances.get("current")
            if bal is None:
                bal = balances.get("available") or 0.0
            accounts.append(
                ProviderAccount(
                    provider_account_id=str(acc["account_id"]),
                    name=str(acc.get("name") or acc.get("official_name") or "Account"),
                    mask=str(acc.get("mask") or "0000"),
                    type=raw_type,
                    subtype=str(acc.get("subtype") or ("credit card" if raw_type == "credit" else "checking")),
                    current_balance=round(float(bal), 2),
                )
            )
        return inst_id, inst_name, accounts

    def sync_transactions_by_token(
        self,
        access_token: str,
        cursor: str | None,
        account_types_by_provider_id: dict[str, str],
    ) -> ProviderSyncBatch:
        """Pull all incremental updates via /transactions/sync pagination loop."""
        next_cursor = cursor or ""
        has_more = True
        added: list[ProviderTransaction] = []
        modified: list[ProviderTransaction] = []
        removed_ids: list[str] = []
        balances: dict[str, float] = {}
        pages = 0

        while has_more and pages < 25:
            pages += 1
            payload: dict[str, Any] = {
                "access_token": access_token,
                "count": 500,
                "options": {"include_original_description": True},
            }
            if next_cursor:
                payload["cursor"] = next_cursor

            data = self._post("/transactions/sync", payload)

            for acc in data.get("accounts") or []:
                acc_id = str(acc.get("account_id") or "")
                bal = (acc.get("balances") or {}).get("current")
                if acc_id and bal is not None:
                    balances[acc_id] = round(float(bal), 2)

            for raw_tx in data.get("added") or []:
                converted = self._convert_tx(raw_tx, account_types_by_provider_id)
                if converted:
                    added.append(converted)

            for raw_tx in data.get("modified") or []:
                converted = self._convert_tx(raw_tx, account_types_by_provider_id)
                if converted:
                    modified.append(converted)

            for rem in data.get("removed") or []:
                rem_id = rem.get("transaction_id")
                if rem_id:
                    removed_ids.append(str(rem_id))

            next_cursor = str(data.get("next_cursor") or next_cursor)
            has_more = bool(data.get("has_more"))

        return ProviderSyncBatch(
            added=added,
            modified=modified,
            removed_ids=removed_ids,
            next_cursor=next_cursor,
            updated_balances=balances,
        )

    def _convert_tx(
        self,
        tx: dict[str, Any],
        account_types_by_provider_id: dict[str, str],
    ) -> ProviderTransaction | None:
        acc_id = str(tx.get("account_id") or "")
        if acc_id not in account_types_by_provider_id:
            return None
        acc_type = account_types_by_provider_id[acc_id]

        pfc = tx.get("personal_finance_category") or {}
        pfc_primary = str(pfc.get("primary") or "")
        pfc_detailed = str(pfc.get("detailed") or "")

        payment_channel = _detect_channel(tx, acc_type)
        amount = round(float(tx.get("amount") or 0.0), 2)
        is_pending = bool(tx.get("pending"))
        tx_date = str(tx.get("authorized_date") or tx.get("date") or "")
        posted_date = None if is_pending else str(tx.get("date") or tx_date)

        merchant = str(tx.get("merchant_name") or tx.get("name") or "Unknown")
        raw_desc = str(tx.get("original_description") or tx.get("name") or merchant)

        suggested = _map_plaid_category(pfc_primary, pfc_detailed)
        confidence = _map_confidence(tx, payment_channel)
        is_transfer = _detect_is_transfer(tx, payment_channel, amount)

        return ProviderTransaction(
            provider_tx_id=str(tx["transaction_id"]),
            provider_account_id=acc_id,
            date=tx_date,
            posted_date=posted_date,
            merchant_name=merchant,
            raw_description=raw_desc,
            amount=amount,
            payment_channel=payment_channel,
            suggested_category=suggested,
            bank_category_code=pfc_primary or str(tx.get("category_id") or ""),
            bank_category_label=pfc_detailed or ", ".join(tx.get("category") or []),
            initial_confidence=confidence,
            is_pending=is_pending,
            is_transfer=is_transfer,
        )

    # --- BankSyncProvider base stubs (Plaid uses Hosted Link & token-based sync) ---

    def list_available_institutions(self) -> list[ProviderInstitution]:
        return []

    def get_institution(self, provider_institution_id: str) -> ProviderInstitution | None:
        return None

    def sync_transactions(
        self,
        provider_institution_id: str,
        selected_account_ids: list[str],
        cursor: str | None,
    ) -> ProviderSyncBatch:
        raise NotImplementedError("Use sync_transactions_by_token for PlaidLiveProvider.")
