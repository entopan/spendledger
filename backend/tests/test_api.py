import json
import sqlite3
import httpx
import pytest
from fastapi.testclient import TestClient

from app.config import settings
from app.database import get_db, init_db
from app.main import app
from app.providers.plaid_live import PlaidLiveProvider
from app.routers import accounts as accounts_router
from app.routers import auth as auth_router
from app.security import (
    ENCRYPTED_PREFIX,
    encrypt_secret,
    decrypt_secret,
    generate_access_token,
    hash_password,
    login_rate_limiter,
    reset_all_rate_limiters,
)


@pytest.fixture()
def client(tmp_path, monkeypatch):
    db_file = tmp_path / "test_spending.db"
    monkeypatch.setattr(settings, "db_path", str(db_file))
    monkeypatch.setattr(settings, "owner_email", "")
    monkeypatch.setattr(settings, "brevo_api_key", "")
    monkeypatch.setattr(settings, "resend_api_key", "")
    monkeypatch.setattr(settings, "email_from", "")
    monkeypatch.setattr(settings, "smtp_host", "")
    monkeypatch.setattr(settings, "smtp_username", "")
    monkeypatch.setattr(settings, "smtp_password", "")
    monkeypatch.setattr(settings, "smtp_from_email", "")
    monkeypatch.setattr(settings, "allow_console_otp", False)
    monkeypatch.setattr(settings, "access_token_hash", "")
    monkeypatch.setattr(settings, "access_token", "")
    monkeypatch.setattr(settings, "auth_username", "")
    monkeypatch.setattr(settings, "auth_password_hash", "")
    monkeypatch.setattr(settings, "auth_password", "")
    monkeypatch.setattr(settings, "auth_required", False)
    monkeypatch.setattr(settings, "plaid_env", "sandbox")
    monkeypatch.setattr(settings, "session_secret", "test-session-secret-for-pytest-only")
    monkeypatch.setattr(settings, "session_idle_timeout_seconds", 0)
    monkeypatch.setattr(settings, "session_cookie_persistent", False)
    monkeypatch.setattr(settings, "encryption_key", "test-encryption-key-for-pytest-only")
    reset_all_rate_limiters()
    init_db(str(db_file))
    with TestClient(app) as c:
        yield c


def test_initial_state_has_no_linked_accounts_and_six_starter_categories(client: TestClient):
    res_accounts = client.get("/api/accounts")
    assert res_accounts.status_code == 200
    assert res_accounts.json() == []

    res_cats = client.get("/api/categories")
    assert res_cats.status_code == 200
    names = [c["name"] for c in res_cats.json()]
    assert names == ["Groceries", "Restaurants", "Travel", "Home", "Shopping", "Other"]

    res_summary = client.get("/api/summary?period=this_month")
    assert res_summary.status_code == 200
    data = res_summary.json()
    assert data["total_spend"] == 0.0
    assert data["linked_account_count"] == 0
    assert data["by_category"] == []


def test_link_fake_bank_sync_and_filter_credit_vs_checking(client: TestClient):
    providers = client.get("/api/providers/institutions").json()
    assert len(providers) >= 3
    atlas = next(p for p in providers if p["provider_institution_id"] == "mock_atlas_bank")
    assert atlas["already_linked"] is False
    acc_ids = [a["provider_account_id"] for a in atlas["accounts"]]

    link_res = client.post(
        "/api/accounts/link",
        json={"provider_institution_id": "mock_atlas_bank", "selected_account_ids": acc_ids},
    )
    assert link_res.status_code == 201
    body = link_res.json()
    assert len(body["institution"]["accounts"]) == 2
    assert body["sync"]["added"] > 20
    inst_id = body["institution"]["id"]

    dup_res = client.post(
        "/api/accounts/link",
        json={"provider_institution_id": "mock_atlas_bank", "selected_account_ids": acc_ids},
    )
    assert dup_res.status_code == 409

    before_count = client.get("/api/transactions?include_transfers=true&limit=500").json()["total_count"]
    sync_res = client.post(f"/api/accounts/{inst_id}/sync")
    assert sync_res.status_code == 200
    sync_body = sync_res.json()
    assert sync_body["added"] == 2
    assert sync_body["modified"] == 1
    after_count = client.get("/api/transactions?include_transfers=true&limit=500").json()["total_count"]
    assert after_count == before_count + 2

    credit_tx = client.get("/api/transactions?account_type=credit").json()
    checking_tx = client.get("/api/transactions?account_type=depository").json()
    assert credit_tx["total_count"] > 0
    assert checking_tx["total_count"] > 0
    assert all(t["account_type"] == "credit" for t in credit_tx["items"])
    assert all(t["account_type"] == "depository" for t in checking_tx["items"])
    assert all(t["bank_category_code"] != "" for t in credit_tx["items"])
    assert all(t["bank_category_label"] != "" for t in checking_tx["items"])
    assert all(0 <= t["category_confidence"] < 100 for t in credit_tx["items"])

    channels = {t["payment_channel"] for t in checking_tx["items"]}
    assert {"zelle", "venmo", "check"}.issubset(channels)
    assert all(t["is_transfer"] is False for t in checking_tx["items"])

    with_transfers = client.get("/api/transactions?account_type=depository&include_transfers=true").json()
    assert with_transfers["total_count"] > checking_tx["total_count"]


def test_summary_excludes_transfers_and_matches_category_totals(client: TestClient):
    client.post(
        "/api/accounts/link",
        json={
            "provider_institution_id": "mock_atlas_bank",
            "selected_account_ids": ["mock_acc_atlas_checking", "mock_acc_atlas_card"],
        },
    )
    summary = client.get("/api/summary?period=last_3_months").json()
    assert summary["total_spend"] > 0
    assert summary["credit_card_spend"] > 0
    assert summary["checking_spend"] > 0
    assert round(summary["credit_card_spend"] + summary["checking_spend"], 2) == summary["total_spend"]

    cat_sum = round(sum(c["total"] for c in summary["by_category"]), 2)
    assert cat_sum == summary["total_spend"]
    assert len(summary["monthly_trend"]) == 6


def test_transaction_edit_and_custom_category_crud(client: TestClient):
    client.post(
        "/api/accounts/link",
        json={
            "provider_institution_id": "mock_meridian_card",
            "selected_account_ids": ["mock_acc_meridian_gold"],
        },
    )

    cat_res = client.post("/api/categories", json={"name": "Coffee & Cafes", "color": "#8B5E3C"})
    assert cat_res.status_code == 201
    custom_cat_id = cat_res.json()["id"]

    tx = client.get("/api/transactions?limit=1").json()["items"][0]
    patch_res = client.patch(
        f"/api/transactions/{tx['id']}",
        json={"category_id": custom_cat_id, "user_note": "Lunch with team"},
    )
    assert patch_res.status_code == 200
    updated = patch_res.json()
    assert updated["category_id"] == custom_cat_id
    assert updated["category_confidence"] == 100
    assert updated["user_note"] == "Lunch with team"

    del_res = client.delete(f"/api/categories/{custom_cat_id}")
    assert del_res.status_code == 204

    refetched = client.get("/api/transactions?search=Lunch+with+team").json()["items"][0]
    assert refetched["category_id"] == "cat_other"


def test_swipe_right_left_and_down_mechanics(client: TestClient):
    client.post(
        "/api/accounts/link",
        json={
            "provider_institution_id": "mock_atlas_bank",
            "selected_account_ids": ["mock_acc_atlas_checking", "mock_acc_atlas_card"],
        },
    )

    queue_res = client.get("/api/transactions/review-queue?limit=40")
    assert queue_res.status_code == 200
    queue = queue_res.json()
    assert queue["total_unverified"] >= 10
    assert queue["can_recover"] is False
    cards = queue["items"]
    assert cards[0]["transaction"]["category_confidence"] <= cards[-1]["transaction"]["category_confidence"]
    assert cards[0]["next_plausible_category"] is not None

    # Pick 3 cards with distinct merchants so Right/Left bulk merchant rules don't overlap c2.
    distinct: list[dict] = []
    seen_merchants: set[str] = set()
    for card in cards:
        m = card["transaction"]["merchant_name"].strip().lower()
        if m not in seen_merchants:
            seen_merchants.add(m)
            distinct.append(card)
        if len(distinct) == 3:
            break
    assert len(distinct) == 3

    c0, c1, c2 = distinct
    right_res = client.post(
        f"/api/transactions/{c0['transaction']['id']}/swipe",
        json={"direction": "right", "presented_alternative_id": c0["next_plausible_category"]["id"]},
    )
    assert right_res.status_code == 200
    assert right_res.json()["assigned_category"]["id"] == c0["current_category"]["id"]
    assert right_res.json()["confidence"] == 100
    assert right_res.json()["can_recover"] is True

    alt_id = c1["next_plausible_category"]["id"]
    left_res = client.post(
        f"/api/transactions/{c1['transaction']['id']}/swipe",
        json={"direction": "left", "presented_alternative_id": alt_id},
    )
    assert left_res.status_code == 200
    assert left_res.json()["assigned_category"]["id"] == alt_id
    assert left_res.json()["confidence"] == 100

    orig_cat_id = c2["current_category"]["id"]
    orig_alt_id = c2["next_plausible_category"]["id"]
    orig_conf = c2["transaction"]["category_confidence"]
    down_res = client.post(
        f"/api/transactions/{c2['transaction']['id']}/swipe",
        json={"direction": "down", "presented_alternative_id": orig_alt_id},
    )
    assert down_res.status_code == 200
    down_body = down_res.json()
    assert orig_cat_id in down_body["rejected_category_ids"]
    assert orig_alt_id in down_body["rejected_category_ids"]
    assert down_body["assigned_category"]["id"] not in (orig_cat_id, orig_alt_id)
    assert down_body["confidence"] == orig_conf
    assert down_body["confidence"] < 100
    assert down_body["updated_card"] is not None
    upd = down_body["updated_card"]
    assert upd["transaction"]["id"] == c2["transaction"]["id"]
    assert upd["current_category"]["id"] not in (orig_cat_id, orig_alt_id)
    assert upd["next_plausible_category"] is not None
    assert upd["next_plausible_category"]["id"] not in (orig_cat_id, orig_alt_id)
    assert upd["next_plausible_category"]["id"] != upd["current_category"]["id"]

    # Card stays immediately at the top of the review queue with its new options.
    next_queue = client.get("/api/transactions/review-queue?limit=100").json()["items"]
    next_ids = [item["transaction"]["id"] for item in next_queue]
    assert c0["transaction"]["id"] not in next_ids
    assert c1["transaction"]["id"] not in next_ids
    assert next_ids[0] == c2["transaction"]["id"]

    # Second consecutive Swipe Down presents a third distinct pair (all 6 starter categories covered in 2 taps).
    second_cat_id = upd["current_category"]["id"]
    second_alt_id = upd["next_plausible_category"]["id"]
    down_res_2 = client.post(
        f"/api/transactions/{c2['transaction']['id']}/swipe",
        json={"direction": "down", "presented_alternative_id": second_alt_id},
    )
    assert down_res_2.status_code == 200
    upd2 = down_res_2.json()["updated_card"]
    assert upd2 is not None
    assert upd2["current_category"]["id"] not in (orig_cat_id, orig_alt_id, second_cat_id, second_alt_id)
    assert upd2["next_plausible_category"]["id"] not in (orig_cat_id, orig_alt_id, second_cat_id, second_alt_id)


def test_swipe_same_merchant_propagation_future_sync_and_recover(client: TestClient):
    link_res = client.post(
        "/api/accounts/link",
        json={
            "provider_institution_id": "mock_atlas_bank",
            "selected_account_ids": ["mock_acc_atlas_checking", "mock_acc_atlas_card"],
        },
    )
    assert link_res.status_code == 201
    inst_id = link_res.json()["institution"]["id"]

    # Recover with empty history returns 404
    assert client.post("/api/transactions/swipe/recover").status_code == 404

    # Find a merchant with multiple unverified transactions (e.g. Trader Joe's, Amazon, Blue Bottle)
    queue = client.get("/api/transactions/review-queue?limit=100").json()
    multi_card = next(c for c in queue["items"] if c["same_merchant_count"] >= 2)
    merchant = multi_card["transaction"]["merchant_name"]
    expected_count = multi_card["same_merchant_count"]
    tx_id = multi_card["transaction"]["id"]
    orig_cat_id = multi_card["current_category"]["id"]
    alt_cat_id = multi_card["next_plausible_category"]["id"]

    # Snapshot all transactions for this merchant before swipe
    before_txs = [
        t
        for t in client.get("/api/transactions?limit=500").json()["items"]
        if t["merchant_name"].strip().lower() == merchant.strip().lower()
    ]
    assert len(before_txs) == expected_count
    assert all(t["category_confidence"] < 100 for t in before_txs)

    # 1. Swipe DOWN should only modify this single transaction (not bulk-confirm siblings)
    down_res = client.post(
        f"/api/transactions/{tx_id}/swipe",
        json={"direction": "down", "presented_alternative_id": alt_cat_id},
    )
    assert down_res.status_code == 200
    assert down_res.json()["merchant_updated_count"] == 1
    mid_txs = [
        t
        for t in client.get("/api/transactions?limit=500").json()["items"]
        if t["merchant_name"].strip().lower() == merchant.strip().lower()
    ]
    assert all(t["category_confidence"] < 100 for t in mid_txs)

    # 2. Recover the Swipe DOWN -> restores exact prior category & rejected list
    rec_down = client.post("/api/transactions/swipe/recover")
    assert rec_down.status_code == 200
    rec_down_body = rec_down.json()
    assert rec_down_body["previous_direction"] == "down"
    assert rec_down_body["restored_count"] == 1
    assert rec_down_body["recovered_card"]["transaction"]["id"] == tx_id
    assert rec_down_body["recovered_card"]["current_category"]["id"] == orig_cat_id
    assert rec_down_body["recovered_card"]["transaction"]["rejected_category_ids"] == []
    assert rec_down_body["can_recover"] is False

    # 3. Swipe LEFT -> updates ALL unverified transactions from the same merchant to 100% confidence!
    left_res = client.post(
        f"/api/transactions/{tx_id}/swipe",
        json={"direction": "left", "presented_alternative_id": alt_cat_id},
    )
    assert left_res.status_code == 200
    left_body = left_res.json()
    assert left_body["merchant_updated_count"] == expected_count
    assert left_body["can_recover"] is True

    after_left = [
        t
        for t in client.get("/api/transactions?limit=500").json()["items"]
        if t["merchant_name"].strip().lower() == merchant.strip().lower()
    ]
    assert all(t["category_id"] == alt_cat_id and t["category_confidence"] == 100 for t in after_left)

    # None of those merchant's transactions remain in the review queue
    after_queue = client.get("/api/transactions/review-queue?limit=100").json()["items"]
    assert all(
        c["transaction"]["merchant_name"].strip().lower() != merchant.strip().lower()
        for c in after_queue
    )

    # 4. Recover the Swipe LEFT -> restores ALL sibling transactions AND removes the merchant rule!
    rec_left = client.post("/api/transactions/swipe/recover")
    assert rec_left.status_code == 200
    rec_left_body = rec_left.json()
    assert rec_left_body["previous_direction"] == "left"
    assert rec_left_body["restored_count"] == expected_count
    assert rec_left_body["recovered_card"]["transaction"]["id"] == tx_id
    assert rec_left_body["recovered_card"]["same_merchant_count"] == expected_count

    restored_txs = [
        t
        for t in client.get("/api/transactions?limit=500").json()["items"]
        if t["merchant_name"].strip().lower() == merchant.strip().lower()
    ]
    assert all(t["category_id"] == orig_cat_id and t["category_confidence"] < 100 for t in restored_txs)

    # 5. Swipe a merchant that appears in incremental sync ("Trader Joe's" or "Sweetgreen"),
    #    confirm to a custom/alternate category, then run incremental sync and verify new tx arrives at 100%!
    tj_tx = next(
        t
        for t in client.get("/api/transactions?limit=500").json()["items"]
        if t["merchant_name"] == "Trader Joe's"
    )
    tj_left = client.post(
        f"/api/transactions/{tj_tx['id']}/swipe",
        json={"direction": "left", "presented_alternative_id": "cat_home"},
    )
    assert tj_left.status_code == 200
    assert tj_left.json()["assigned_category"]["id"] == "cat_home"

    # Incremental sync on Atlas adds a new "Trader Joe's" transaction -> should inherit cat_home @ 100%!
    sync_res = client.post(f"/api/accounts/{inst_id}/sync")
    assert sync_res.status_code == 200
    assert sync_res.json()["added"] == 2
    tj_all = [
        t
        for t in client.get("/api/transactions?limit=500").json()["items"]
        if t["merchant_name"] == "Trader Joe's"
    ]
    assert all(t["category_id"] == "cat_home" and t["category_confidence"] == 100 for t in tj_all)



def test_plaid_hosted_link_sync_update_mode_and_unlink(client: TestClient, monkeypatch):
    """End-to-end test of PlaidLiveProvider with simulated Plaid HTTP responses."""
    state = {"session_completed": False, "sync_calls": 0, "removed_items": []}

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers.get("PLAID-CLIENT-ID") == "test_client_id_24chars000"
        assert request.headers.get("PLAID-SECRET") == "test_sandbox_secret_0000"
        path = request.url.path
        body = json.loads(request.content.decode())

        if path == "/link/token/create":
            is_update = "access_token" in body
            return httpx.Response(
                200,
                json={
                    "link_token": "link-sandbox-update" if is_update else "link-sandbox-new",
                    "hosted_link_url": "https://hosted.plaid.com/link/test-session",
                    "expiration": "2026-12-08T00:00:00Z",
                },
            )

        if path == "/link/token/get":
            if body["link_token"] == "link-sandbox-update":
                return httpx.Response(
                    200,
                    json={"link_sessions": [{"finished_at": "2026-12-07T22:00:00Z", "results": {}}]},
                )
            if not state["session_completed"]:
                return httpx.Response(200, json={"link_sessions": []})
            return httpx.Response(
                200,
                json={
                    "link_sessions": [
                        {
                            "finished_at": "2026-12-07T22:00:00Z",
                            "results": {
                                "item_add_results": [
                                    {
                                        "public_token": "public-sandbox-abc",
                                        "institution": {"institution_id": "ins_56", "name": "Chase"},
                                    }
                                ]
                            },
                        }
                    ]
                },
            )

        if path == "/item/public_token/exchange":
            return httpx.Response(
                200,
                json={"access_token": "access-sandbox-xyz", "item_id": "item_plaid_1"},
            )

        if path == "/accounts/get":
            return httpx.Response(
                200,
                json={
                    "item": {"institution_id": "ins_56"},
                    "accounts": [
                        {
                            "account_id": "plaid_acc_chk",
                            "name": "Chase Total Checking",
                            "mask": "1111",
                            "type": "depository",
                            "subtype": "checking",
                            "balances": {"current": 4500.25},
                        },
                        {
                            "account_id": "plaid_acc_cc",
                            "name": "Chase Sapphire",
                            "mask": "2222",
                            "type": "credit",
                            "subtype": "credit card",
                            "balances": {"current": 612.80},
                        },
                    ],
                },
            )

        if path == "/transactions/sync":
            state["sync_calls"] += 1
            if state["sync_calls"] == 2:
                # Simulate bank requiring re-auth on 2nd sync
                return httpx.Response(
                    400,
                    json={
                        "error_type": "ITEM_ERROR",
                        "error_code": "ITEM_LOGIN_REQUIRED",
                        "error_message": "the login details of this item have changed",
                    },
                )
            if state["sync_calls"] == 1:
                return httpx.Response(
                    200,
                    json={
                        "accounts": [{"account_id": "plaid_acc_cc", "balances": {"current": 640.00}}],
                        "added": [
                            {
                                "transaction_id": "ptx_1",
                                "account_id": "plaid_acc_cc",
                                "date": "2026-12-05",
                                "authorized_date": "2026-12-04",
                                "merchant_name": "Trader Joe's",
                                "name": "TRADER JOE S #101",
                                "amount": 85.40,
                                "payment_channel": "in store",
                                "pending": False,
                                "personal_finance_category": {
                                    "primary": "FOOD_AND_DRINK",
                                    "detailed": "FOOD_AND_DRINK_GROCERIES",
                                    "confidence_level": "VERY_HIGH",
                                },
                            },
                            {
                                "transaction_id": "ptx_2",
                                "account_id": "plaid_acc_chk",
                                "date": "2026-12-05",
                                "merchant_name": "Zelle to Alex",
                                "name": "ZELLE PAYMENT TO ALEX",
                                "amount": 120.00,
                                "payment_channel": "other",
                                "pending": False,
                                "personal_finance_category": {
                                    "primary": "TRANSFER_OUT",
                                    "detailed": "TRANSFER_OUT_ACCOUNT_TRANSFER",
                                    "confidence_level": "HIGH",
                                },
                            },
                            {
                                "transaction_id": "ptx_3",
                                "account_id": "plaid_acc_chk",
                                "date": "2026-12-03",
                                "name": "PAYROLL DIRECT DEPOSIT",
                                "amount": -3500.00,
                                "payment_channel": "other",
                                "pending": False,
                                "personal_finance_category": {
                                    "primary": "INCOME",
                                    "detailed": "INCOME_WAGES",
                                    "confidence_level": "VERY_HIGH",
                                },
                            },
                            {
                                "transaction_id": "ptx_4",
                                "account_id": "plaid_acc_cc",
                                "date": "2026-12-06",
                                "merchant_name": "Amazon",
                                "name": "AMZN MKTP US",
                                "amount": 54.99,
                                "payment_channel": "online",
                                "pending": False,
                                "personal_finance_category": {
                                    "primary": "GENERAL_MERCHANDISE",
                                    "detailed": "GENERAL_MERCHANDISE_ONLINE_MARKETPLACES",
                                    "confidence_level": "VERY_HIGH",
                                },
                            },
                        ],
                        "modified": [],
                        "removed": [],
                        "next_cursor": "cursor_1",
                        "has_more": False,
                    },
                )
            return httpx.Response(
                200,
                json={"added": [], "modified": [], "removed": [], "next_cursor": "cursor_2", "has_more": False},
            )

        if path == "/item/remove":
            state["removed_items"].append(body["access_token"])
            return httpx.Response(200, json={"request_id": "req_1"})

        raise AssertionError(f"Unexpected Plaid call: {path}")

    mock_http = httpx.Client(transport=httpx.MockTransport(handler))
    plaid_provider = PlaidLiveProvider(
        client_id="test_client_id_24chars000",
        secret="test_sandbox_secret_0000",
        env="sandbox",
        http_client=mock_http,
    )
    monkeypatch.setattr(accounts_router, "get_plaid_provider", lambda: plaid_provider)
    monkeypatch.setattr("app.services.sync_service.get_plaid_provider", lambda: plaid_provider)

    # 1. Create Hosted Link session
    tok_res = client.post("/api/plaid/link-token")
    assert tok_res.status_code == 200
    tok = tok_res.json()
    assert tok["link_token"] == "link-sandbox-new"
    assert tok["hosted_link_url"].startswith("https://hosted.plaid.com/")

    # 2. Polling before user finishes returns pending
    pend_res = client.post("/api/plaid/complete", json={"link_token": tok["link_token"]})
    assert pend_res.status_code == 200
    assert pend_res.json()["status"] == "pending"

    # 3. User finishes Hosted Link -> exchanges token, saves accounts, syncs transactions
    state["session_completed"] = True
    done_res = client.post("/api/plaid/complete", json={"link_token": tok["link_token"]})
    assert done_res.status_code == 200
    done = done_res.json()
    assert done["status"] == "linked"
    assert done["institution"]["name"] == "Chase"
    assert done["institution"]["provider_type"] == "plaid"
    assert done["sync"]["added"] == 4
    inst_id = done["institution"]["id"]

    # 3b. Verify Plaid access token is stored encrypted at rest (not plaintext)
    with get_db() as conn:
        raw_token = conn.execute(
            "SELECT provider_access_token FROM institutions WHERE id = ?", (inst_id,)
        ).fetchone()["provider_access_token"]
    assert raw_token.startswith(ENCRYPTED_PREFIX)
    assert "access-sandbox-xyz" not in raw_token

    # 4. Verify mapping: Payroll auto-labeled as salary income (excluded from spending),
    #    Zelle stays low-conf spending, and Amazon is capped at 48%.
    txs = client.get("/api/transactions").json()["items"]
    assert len(txs) == 3
    assert all(t["is_transfer"] is False and t["is_income"] is False for t in txs)
    by_merchant = {t["merchant_name"]: t for t in txs}
    assert by_merchant["Trader Joe's"]["category_name"] == "Groceries"
    assert by_merchant["Trader Joe's"]["category_confidence"] == 92
    assert by_merchant["Trader Joe's"]["bank_category_label"] == "FOOD_AND_DRINK_GROCERIES"
    assert by_merchant["Zelle to Alex"]["payment_channel"] == "zelle"
    assert by_merchant["Zelle to Alex"]["category_confidence"] <= 25
    assert by_merchant["Amazon"]["category_name"] == "Shopping"
    assert by_merchant["Amazon"]["category_confidence"] == 48

    income_res = client.get("/api/transactions?tx_type=income").json()
    assert income_res["total_count"] == 1
    assert income_res["total_income"] == 3500.00
    assert income_res["items"][0]["merchant_name"] == "PAYROLL DIRECT DEPOSIT"
    assert income_res["items"][0]["is_income"] is True
    assert income_res["items"][0]["income_source"] == "salary"
    assert income_res["items"][0]["is_transfer"] is False

    all_res = client.get("/api/transactions?tx_type=all").json()
    assert all_res["total_count"] == 4

    # 5. Simulate ITEM_LOGIN_REQUIRED -> marks institution needs_reauth, then repair via Update Mode
    err_sync = client.post(f"/api/accounts/{inst_id}/sync")
    assert err_sync.status_code == 400
    insts = client.get("/api/accounts").json()
    assert insts[0]["status"] == "needs_reauth"

    upd_tok = client.post("/api/plaid/link-token", json={"institution_id": inst_id}).json()
    assert upd_tok["mode"] == "update"
    upd_done = client.post("/api/plaid/complete", json={"link_token": upd_tok["link_token"]}).json()
    assert upd_done["status"] == "updated"
    assert upd_done["institution"]["status"] == "connected"

    # 6. Unlinking calls Plaid /item/remove cleanly
    del_res = client.delete(f"/api/accounts/{inst_id}")
    assert del_res.status_code == 204
    assert state["removed_items"] == ["access-sandbox-xyz"]


def test_single_user_password_auth_login_cookie_rotation_and_logout(
    client: TestClient, monkeypatch
):
    pw_hash = hash_password("Correct-Horse-Battery-42!")
    monkeypatch.setattr(settings, "auth_password_hash", pw_hash)

    # Healthcheck stays open; auth status reports locked; all financial routes return 401
    assert client.get("/api/health").status_code == 200
    status_res = client.get("/api/auth/status")
    assert status_res.status_code == 200
    assert status_res.json()["auth_enabled"] is True
    assert status_res.json()["authenticated"] is False
    assert status_res.json()["username_required"] is False

    for path in ("/api/accounts", "/api/categories", "/api/summary?period=this_month", "/api/transactions", "/api/config/status"):
        assert client.get(path).status_code == 401

    # Wrong password rejected
    bad = client.post("/api/auth/login", json={"username": "owner", "password": "wrong-password"})
    assert bad.status_code == 401

    # Correct password sets HttpOnly SameSite=Lax session cookie
    good = client.post(
        "/api/auth/login",
        json={"username": "owner", "password": "Correct-Horse-Battery-42!"},
    )
    assert good.status_code == 200
    assert good.json()["authenticated"] is True
    set_cookie = good.headers.get("set-cookie", "").lower()
    assert "spendledger_session=" in set_cookie
    assert "httponly" in set_cookie
    assert "samesite=lax" in set_cookie

    # Protected routes now succeed
    assert client.get("/api/auth/status").json()["authenticated"] is True
    assert client.get("/api/accounts").status_code == 200
    assert client.get("/api/summary?period=this_month").status_code == 200

    # Rotating the password hash immediately invalidates existing session cookies
    monkeypatch.setattr(settings, "auth_password_hash", hash_password("Brand-New-Password-99!"))
    assert client.get("/api/accounts").status_code == 401
    assert client.get("/api/auth/status").json()["authenticated"] is False

    # Sign in with new password, then sign out -> 401 again
    assert client.post(
        "/api/auth/login",
        json={"username": "owner", "password": "Brand-New-Password-99!"},
    ).status_code == 200
    assert client.get("/api/accounts").status_code == 200

    out = client.post("/api/auth/logout")
    assert out.status_code == 200
    assert out.json()["authenticated"] is False
    assert client.get("/api/accounts").status_code == 401


def test_auth_optional_username_rate_limiting_and_fail_closed_production(
    client: TestClient, monkeypatch
):
    # 1. Fail-closed safeguard when production/auth_required has no password configured
    monkeypatch.setattr(settings, "auth_required", True)
    mis = client.get("/api/auth/status").json()
    assert mis["misconfigured"] is True
    assert mis["authenticated"] is False
    assert client.get("/api/accounts").status_code == 503
    assert client.post("/api/auth/login", json={"password": "anything"}).status_code == 503

    # 2. Optional username enforcement (case-insensitive) + brute-force rate limiting
    monkeypatch.setattr(settings, "auth_username", "Alice@Example.com")
    monkeypatch.setattr(settings, "auth_password_hash", hash_password("SuperSecretPass123"))

    assert client.get("/api/auth/status").json()["username_required"] is True

    # 5 failed attempts (wrong username or wrong password) trigger 429 on 6th attempt
    for i in range(5):
        res = client.post(
            "/api/auth/login",
            json={"username": "bob" if i == 0 else "alice@example.com", "password": "SuperSecretPass123" if i == 0 else f"bad-{i}"},
        )
        assert res.status_code == 401

    blocked = client.post(
        "/api/auth/login",
        json={"username": "alice@example.com", "password": "SuperSecretPass123"},
    )
    assert blocked.status_code == 429
    assert int(blocked.headers.get("retry-after", "0")) > 0

    # Different IP (via X-Forwarded-For) with matching case-insensitive username succeeds
    ok = client.post(
        "/api/auth/login",
        json={"username": "alice@example.com", "password": "SuperSecretPass123"},
        headers={"X-Forwarded-For": "203.0.113.55"},
    )
    assert ok.status_code == 200
    assert ok.json()["authenticated"] is True
    assert client.get("/api/accounts").status_code == 200


def test_access_token_auth_login_cookie_rotation_and_logout(
    client: TestClient, monkeypatch
):
    token = generate_access_token()
    assert token.startswith("sl_")
    monkeypatch.setattr(settings, "access_token_hash", hash_password(token))

    status_res = client.get("/api/auth/status").json()
    assert status_res["auth_enabled"] is True
    assert status_res["authenticated"] is False
    assert status_res["auth_mode"] == "token"
    assert status_res["username_required"] is False

    # Protected routes reject unauthenticated access
    assert client.get("/api/accounts").status_code == 401

    # Wrong token fails with specific message
    bad = client.post("/api/auth/login", json={"token": "sl_wrong_token"})
    assert bad.status_code == 401
    assert bad.json()["detail"] == "Invalid access token."

    # Valid token sets HttpOnly cookie and unlocks protected endpoints
    good = client.post("/api/auth/login", json={"token": token})
    assert good.status_code == 200
    assert good.json()["authenticated"] is True
    assert good.json()["auth_mode"] == "token"
    assert client.get("/api/accounts").status_code == 200
    assert client.get("/api/summary?period=this_month").status_code == 200

    # Rotating the access token immediately invalidates the old session cookie
    next_token = generate_access_token()
    monkeypatch.setattr(settings, "access_token_hash", hash_password(next_token))
    assert client.get("/api/accounts").status_code == 401

    # Unlocking with rotated token succeeds; logout locks again
    assert client.post("/api/auth/login", json={"token": next_token}).status_code == 200
    assert client.get("/api/accounts").status_code == 200
    assert client.post("/api/auth/logout").json()["authenticated"] is False
    assert client.get("/api/accounts").status_code == 401


def test_transactions_pagination_offset_and_has_more(client: TestClient):
    link_res = client.post(
        "/api/accounts/link",
        json={
            "provider_institution_id": "mock_atlas_bank",
            "selected_account_ids": ["mock_acc_atlas_checking", "mock_acc_atlas_card"],
        },
    )
    assert link_res.status_code == 201

    full = client.get("/api/transactions?limit=500&offset=0").json()
    total_count = full["total_count"]
    total_spend = full["total_spend"]
    assert total_count > 30
    assert full["has_more"] is False
    assert full["next_offset"] is None
    full_ids = [t["id"] for t in full["items"]]
    assert len(full_ids) == total_count

    # Walk through all pages of size 15 and confirm exact parity with zero duplicates/gaps.
    collected_ids: list[str] = []
    offset = 0
    pages = 0
    while True:
        page = client.get(f"/api/transactions?limit=15&offset={offset}").json()
        pages += 1
        assert page["total_count"] == total_count
        assert page["total_spend"] == total_spend
        collected_ids.extend(t["id"] for t in page["items"])

        if page["has_more"]:
            assert page["next_offset"] == offset + len(page["items"])
            offset = page["next_offset"]
        else:
            assert page["next_offset"] is None
            break
        assert pages < 20

    assert pages >= 3
    assert collected_ids == full_ids

    # Offset past end returns empty list cleanly with has_more=False.
    beyond = client.get(f"/api/transactions?limit=15&offset={total_count + 10}").json()
    assert beyond["items"] == []
    assert beyond["total_count"] == total_count
    assert beyond["has_more"] is False
    assert beyond["next_offset"] is None


def test_transactions_date_range_filtering_and_pagination(client: TestClient):
    link_res = client.post(
        "/api/accounts/link",
        json={
            "provider_institution_id": "mock_atlas_bank",
            "selected_account_ids": ["mock_acc_atlas_checking", "mock_acc_atlas_card"],
        },
    )
    assert link_res.status_code == 201

    all_tx = client.get("/api/transactions?limit=500").json()["items"]
    dates = sorted({t["date"] for t in all_tx})
    assert len(dates) >= 6

    start_d = dates[len(dates) // 3]
    end_d = dates[(2 * len(dates)) // 3]
    expected = [t for t in all_tx if start_d <= t["date"] <= end_d]
    assert len(expected) > 0

    filtered = client.get(
        f"/api/transactions?start_date={start_d}&end_date={end_d}&limit=500"
    ).json()
    assert filtered["total_count"] == len(expected)
    assert [t["id"] for t in filtered["items"]] == [t["id"] for t in expected]
    assert filtered["total_spend"] == round(sum(t["amount"] for t in expected), 2)
    assert all(start_d <= t["date"] <= end_d for t in filtered["items"])

    # Open-ended start_date only and end_date only
    from_only = client.get(f"/api/transactions?start_date={start_d}&limit=500").json()
    assert all(t["date"] >= start_d for t in from_only["items"])
    assert from_only["total_count"] >= filtered["total_count"]

    to_only = client.get(f"/api/transactions?end_date={end_d}&limit=500").json()
    assert all(t["date"] <= end_d for t in to_only["items"])
    assert to_only["total_count"] >= filtered["total_count"]

    # Invalid date format rejected cleanly with 422
    bad = client.get("/api/transactions?start_date=not-a-date")
    assert bad.status_code == 422


def test_email_otp_login_rate_limits_and_fail_closed_in_production(
    tmp_path, monkeypatch
):
    db_file = tmp_path / "otp_auth.db"
    monkeypatch.setattr(settings, "db_path", str(db_file))
    monkeypatch.setattr(settings, "owner_email", "alice@example.com")
    monkeypatch.setattr(settings, "auth_required", True)
    monkeypatch.setattr(settings, "plaid_env", "production")
    monkeypatch.setattr(settings, "brevo_api_key", "")
    monkeypatch.setattr(settings, "resend_api_key", "")
    monkeypatch.setattr(settings, "email_from", "")
    monkeypatch.setattr(settings, "smtp_host", "")
    monkeypatch.setattr(settings, "smtp_username", "")
    monkeypatch.setattr(settings, "smtp_password", "")
    monkeypatch.setattr(settings, "smtp_from_email", "")
    monkeypatch.setattr(settings, "allow_console_otp", True)
    monkeypatch.setattr(settings, "session_secret", "otp-test-session-secret")
    monkeypatch.setattr(settings, "encryption_key", "otp-test-encryption-key")
    reset_all_rate_limiters()
    init_db(str(db_file))

    sent_emails: list[tuple[str, str, int]] = []

    def fake_send(to_email: str, code: str, ttl_minutes: int) -> str:
        sent_emails.append((to_email, code, ttl_minutes))
        return "smtp"

    monkeypatch.setattr(auth_router, "send_login_passcode", fake_send)

    with TestClient(app) as c:
        # Production MUST fail closed (503) if SMTP is missing, even if allow_console_otp=True.
        st = c.get("/api/auth/status").json()
        assert st["auth_mode"] == "email_otp"
        assert st["misconfigured"] is True
        assert c.get("/api/accounts").status_code == 503
        assert c.post("/api/auth/request-code", json={"email": "alice@example.com"}).status_code == 503

        # Configure SMTP -> now ready in email_otp mode; legacy token /login is disabled.
        monkeypatch.setattr(settings, "smtp_host", "smtp.gmail.com")
        monkeypatch.setattr(settings, "smtp_username", "alice@example.com")
        monkeypatch.setattr(settings, "smtp_password", "fake-app-password")
        assert c.post("/api/auth/login", json={"token": "sl_anything"}).status_code == 400

        # Unregistered email gets neutral 200 without sending any email (no enumeration).
        unreg = c.post("/api/auth/request-code", json={"email": "stranger@example.com"})
        assert unreg.status_code == 200
        assert len(sent_emails) == 0

        # Registered owner gets a 6-digit code with exact 10-minute expiration; raw code is NOT stored.
        assert settings.otp_ttl_minutes == 10
        req = c.post("/api/auth/request-code", json={"email": "ALICE@EXAMPLE.COM"})
        assert req.status_code == 200
        assert len(sent_emails) == 1
        target_email, code, ttl_sent = sent_emails[0]
        assert target_email == "alice@example.com"
        assert ttl_sent == 10
        assert len(code) == 6 and code.isdigit()

        with get_db(str(db_file)) as conn:
            otp_row = conn.execute(
                "SELECT code_hash, created_at, expires_at FROM email_passcodes WHERE email = 'alice@example.com'"
            ).fetchone()
            assert otp_row["code_hash"] != code
            from datetime import datetime, timedelta

            ttl_delta = datetime.fromisoformat(otp_row["expires_at"]) - datetime.fromisoformat(
                otp_row["created_at"]
            )
            assert ttl_delta == timedelta(minutes=10)

        # Immediate resend hits cooldown (429).
        assert c.post("/api/auth/request-code", json={"email": "alice@example.com"}).status_code == 429

        # Wrong code rejected with 401.
        wrong_code = "000000" if code != "000000" else "999999"
        assert c.post(
            "/api/auth/verify-code", json={"email": "alice@example.com", "code": wrong_code}
        ).status_code == 401

        # Valid code (even spaced "123 456") succeeds and unlocks API.
        spaced = f"{code[:3]} {code[3:]}"
        verify = c.post("/api/auth/verify-code", json={"email": "alice@example.com", "code": spaced})
        assert verify.status_code == 200
        vbody = verify.json()
        assert vbody["authenticated"] is True
        assert vbody["user"]["email"] == "alice@example.com"
        assert vbody["user"]["role"] == "admin"
        assert c.get("/api/accounts").status_code == 200

        # Replaying the same single-use code fails after logout.
        c.post("/api/auth/logout")
        assert c.get("/api/accounts").status_code == 401
        assert c.post(
            "/api/auth/verify-code", json={"email": "alice@example.com", "code": code}
        ).status_code == 401

        # A code past its 10-minute expiration window is rejected with 401 and burned.
        reset_all_rate_limiters()
        assert c.post("/api/auth/request-code", json={"email": "alice@example.com"}).status_code == 200
        _, second_code, _ = sent_emails[-1]
        from datetime import datetime, timedelta, timezone

        expired_iso = (datetime.now(timezone.utc).replace(microsecond=0) - timedelta(seconds=1)).isoformat()
        with get_db(str(db_file)) as conn:
            conn.execute(
                "UPDATE email_passcodes SET expires_at = ? WHERE email = 'alice@example.com' AND used_at IS NULL",
                (expired_iso,),
            )
        exp_res = c.post(
            "/api/auth/verify-code", json={"email": "alice@example.com", "code": second_code}
        )
        assert exp_res.status_code == 401
        assert "expired" in exp_res.json()["detail"].lower()


def test_multi_user_strict_data_isolation_and_admin_management(tmp_path, monkeypatch):
    db_file = tmp_path / "multi_user.db"
    monkeypatch.setattr(settings, "db_path", str(db_file))
    monkeypatch.setattr(settings, "owner_email", "alice@example.com")
    monkeypatch.setattr(settings, "auth_required", True)
    monkeypatch.setattr(settings, "plaid_env", "sandbox")
    monkeypatch.setattr(settings, "allow_console_otp", True)
    monkeypatch.setattr(settings, "smtp_host", "")
    monkeypatch.setattr(settings, "session_secret", "multi-user-session-secret")
    monkeypatch.setattr(settings, "encryption_key", "multi-user-encryption-key")
    reset_all_rate_limiters()
    init_db(str(db_file))

    sent: dict[str, str] = {}

    def capture_send(to_email: str, code: str, ttl_minutes: int) -> str:
        sent[to_email] = code
        return "console"

    monkeypatch.setattr(auth_router, "send_login_passcode", capture_send)

    def sign_in(c: TestClient, email: str) -> None:
        reset_all_rate_limiters()
        assert c.post("/api/auth/request-code", json={"email": email}).status_code == 200
        code = sent[email]
        res = c.post("/api/auth/verify-code", json={"email": email, "code": code})
        assert res.status_code == 200

    with TestClient(app) as alice, TestClient(app) as bob:
        # 1. Alice (admin) logs in, links mock bank, creates custom category, swipes a card.
        sign_in(alice, "alice@example.com")
        link_a = alice.post(
            "/api/accounts/link",
            json={
                "provider_institution_id": "mock_atlas_bank",
                "selected_account_ids": ["mock_acc_atlas_checking", "mock_acc_atlas_card"],
            },
        )
        assert link_a.status_code == 201
        alice_inst_id = link_a.json()["institution"]["id"]

        alice_cat = alice.post("/api/categories", json={"name": "Pets", "color": "#2563EB"})
        assert alice_cat.status_code == 201
        alice_cat_id = alice_cat.json()["id"]

        alice_txs = alice.get("/api/transactions?limit=500").json()
        assert alice_txs["total_count"] > 20
        alice_tx_id = alice_txs["items"][0]["id"]

        alice_card = alice.get("/api/transactions/review-queue?limit=10").json()["items"][0]
        assert alice.post(
            f"/api/transactions/{alice_card['transaction']['id']}/swipe",
            json={"direction": "right"},
        ).status_code == 200

        # 2. Alice registers Bob as a member via Admin API.
        reg_bob = alice.post(
            "/api/admin/users",
            json={"email": "bob@example.com", "display_name": "Bob", "role": "member"},
        )
        assert reg_bob.status_code == 201
        bob_id = reg_bob.json()["id"]

        # 3. Bob signs in and sees a 100% isolated empty workspace.
        sign_in(bob, "bob@example.com")
        assert bob.get("/api/admin/users").status_code == 403
        assert bob.get("/api/accounts").json() == []
        assert bob.get("/api/transactions").json()["total_count"] == 0
        assert bob.get("/api/summary?period=all").json()["total_spend"] == 0.0
        assert bob.get("/api/transactions/review-queue").json()["total_unverified"] == 0
        assert bob.get("/api/transactions/review-queue").json()["can_recover"] is False
        bob_cats = [c["name"] for c in bob.get("/api/categories").json()]
        assert "Pets" not in bob_cats
        assert len(bob_cats) == 6

        # 4. Zero IDOR: Bob cannot edit, swipe, sync, or unlink Alice's resources.
        assert bob.patch(f"/api/transactions/{alice_tx_id}", json={"user_note": "hijack"}).status_code == 404
        assert bob.post(
            f"/api/transactions/{alice_tx_id}/swipe", json={"direction": "right"}
        ).status_code == 404
        assert bob.post(f"/api/accounts/{alice_inst_id}/sync").status_code == 404
        assert bob.delete(f"/api/accounts/{alice_inst_id}").status_code == 404
        assert bob.patch(f"/api/categories/{alice_cat_id}", json={"name": "Stolen"}).status_code == 404
        assert bob.post("/api/transactions/swipe/recover").status_code == 404

        # 5. Bob can link the exact same mock bank independently and swipe/recover without affecting Alice.
        link_b = bob.post(
            "/api/accounts/link",
            json={
                "provider_institution_id": "mock_atlas_bank",
                "selected_account_ids": ["mock_acc_atlas_card"],
            },
        )
        assert link_b.status_code == 201
        bob_tx_id = bob.get("/api/transactions?limit=5").json()["items"][0]["id"]
        # Bob cannot assign Alice's category ID to his own transaction.
        assert bob.patch(
            f"/api/transactions/{bob_tx_id}", json={"category_id": alice_cat_id}
        ).status_code == 400

        # 6. Admin revoking Bob's sessions immediately invalidates Bob's cookie.
        revoke = alice.patch(f"/api/admin/users/{bob_id}", json={"revoke_sessions": True})
        assert revoke.status_code == 200
        assert bob.get("/api/accounts").status_code == 401

        # 7. Admin disabling Bob prevents him from logging in again; Alice's data remains untouched.
        disable = alice.patch(f"/api/admin/users/{bob_id}", json={"is_active": False})
        assert disable.status_code == 200
        sent.clear()
        reset_all_rate_limiters()
        alice.post("/api/auth/request-code", json={"email": "bob@example.com"})
        assert "bob@example.com" not in sent
        assert alice.get("/api/transactions?limit=500").json()["total_count"] == alice_txs["total_count"]


def test_legacy_single_user_database_migrates_with_zero_data_loss(tmp_path, monkeypatch):
    import sqlite3

    legacy_db = tmp_path / "legacy_spending.db"
    monkeypatch.setattr(settings, "db_path", str(legacy_db))
    monkeypatch.setattr(settings, "owner_email", "owner@example.com")
    monkeypatch.setattr(settings, "session_secret", "mig-session-secret")
    monkeypatch.setattr(settings, "encryption_key", "mig-encryption-key")

    enc_token = encrypt_secret("access-production-bilt-secret-token")

    # Build a genuine pre-multi-user single-user SQLite database matching Railway's schema.
    conn = sqlite3.connect(str(legacy_db))
    conn.executescript(
        """
        CREATE TABLE institutions (
            id TEXT PRIMARY KEY,
            provider_item_id TEXT UNIQUE NOT NULL,
            provider_institution_id TEXT NOT NULL,
            name TEXT NOT NULL,
            provider_type TEXT NOT NULL DEFAULT 'mock',
            provider_access_token TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'connected',
            error_message TEXT NOT NULL DEFAULT '',
            sync_cursor TEXT,
            last_synced_at TEXT,
            created_at TEXT NOT NULL
        );
        CREATE TABLE pending_link_sessions (
            link_token TEXT PRIMARY KEY,
            hosted_link_url TEXT NOT NULL,
            mode TEXT NOT NULL DEFAULT 'new',
            institution_id TEXT,
            created_at TEXT NOT NULL
        );
        CREATE TABLE accounts (
            id TEXT PRIMARY KEY,
            institution_id TEXT NOT NULL,
            provider_account_id TEXT UNIQUE NOT NULL,
            name TEXT NOT NULL,
            mask TEXT NOT NULL,
            type TEXT NOT NULL,
            subtype TEXT NOT NULL,
            current_balance REAL NOT NULL DEFAULT 0.0,
            is_active INTEGER NOT NULL DEFAULT 1
        );
        CREATE TABLE categories (
            id TEXT PRIMARY KEY,
            name TEXT UNIQUE NOT NULL,
            color TEXT NOT NULL,
            sort_order INTEGER NOT NULL DEFAULT 100
        );
        CREATE TABLE transactions (
            id TEXT PRIMARY KEY,
            account_id TEXT NOT NULL,
            provider_tx_id TEXT UNIQUE NOT NULL,
            date TEXT NOT NULL,
            posted_date TEXT,
            merchant_name TEXT NOT NULL,
            raw_description TEXT NOT NULL,
            amount REAL NOT NULL,
            payment_channel TEXT NOT NULL DEFAULT 'card',
            bank_category_code TEXT NOT NULL DEFAULT '',
            bank_category_label TEXT NOT NULL DEFAULT '',
            category_id TEXT NOT NULL,
            category_confidence INTEGER NOT NULL DEFAULT 50,
            rejected_category_ids TEXT NOT NULL DEFAULT '[]',
            last_reviewed_at TEXT,
            user_note TEXT NOT NULL DEFAULT '',
            is_pending INTEGER NOT NULL DEFAULT 0,
            is_transfer INTEGER NOT NULL DEFAULT 0
        );
        CREATE TABLE merchant_rules (
            merchant_key TEXT PRIMARY KEY,
            category_id TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE TABLE swipe_history (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            tx_id TEXT NOT NULL,
            direction TEXT NOT NULL,
            merchant_key TEXT NOT NULL DEFAULT '',
            affected_snapshots TEXT NOT NULL,
            previous_rule_category_id TEXT,
            created_at TEXT NOT NULL
        );
        """
    )
    conn.execute(
        "INSERT INTO categories VALUES ('cat_groceries', 'Groceries', '#2D6A4F', 1)"
    )
    conn.execute(
        "INSERT INTO categories VALUES ('cat_other', 'Other', '#64748B', 6)"
    )
    conn.execute(
        "INSERT INTO categories VALUES ('cat_custom_coffee', 'Coffee', '#8B5E3C', 7)"
    )
    conn.execute(
        """
        INSERT INTO institutions VALUES (
            'inst_bilt', 'item_bilt_1', 'ins_bilt', 'Bilt Rewards', 'plaid', ?,
            'connected', '', 'cursor_abc', '2026-12-10T10:00:00+00:00', '2026-12-08T00:00:00+00:00'
        )
        """,
        (enc_token,),
    )
    conn.execute(
        """
        INSERT INTO accounts VALUES (
            'acc_bilt_1', 'inst_bilt', 'plaid_acc_1', 'Bilt Mastercard', '4242',
            'credit', 'credit card', 1234.56, 1
        )
        """
    )
    conn.execute(
        """
        INSERT INTO transactions VALUES (
            'tx_bilt_1', 'acc_bilt_1', 'plaid_tx_1', '2026-12-09', '2026-12-10',
            'Blue Bottle Coffee', 'BLUE BOTTLE #4', 7.50, 'card', 'FOOD_AND_DRINK',
            'Coffee', 'cat_custom_coffee', 100, '[]', '2026-12-10T01:00:00+00:00',
            'Morning latte', 0, 0
        )
        """
    )
    conn.execute(
        "INSERT INTO merchant_rules VALUES ('blue bottle coffee', 'cat_custom_coffee', '2026-12-10T01:00:00+00:00')"
    )
    conn.execute(
        """
        INSERT INTO swipe_history (tx_id, direction, merchant_key, affected_snapshots, previous_rule_category_id, created_at)
        VALUES ('tx_bilt_1', 'right', 'blue bottle coffee', '[]', NULL, '2026-12-10T01:00:00+00:00')
        """
    )
    conn.commit()
    conn.close()

    # Run startup init_db -> triggers automatic backup + multi-user migration.
    init_db(str(legacy_db))

    backup_file = tmp_path / "legacy_spending.db.pre_multiuser.bak"
    assert backup_file.exists()

    with get_db(str(legacy_db)) as migrated:
        owner = migrated.execute("SELECT * FROM users WHERE id = 'usr_owner'").fetchone()
        assert owner is not None
        assert owner["email"] == "owner@example.com"
        assert owner["role"] == "admin"

        inst = migrated.execute("SELECT * FROM institutions WHERE id = 'inst_bilt'").fetchone()
        assert inst["user_id"] == "usr_owner"
        assert inst["sync_cursor"] == "cursor_abc"
        assert decrypt_secret(inst["provider_access_token"]) == "access-production-bilt-secret-token"

        tx = migrated.execute("SELECT * FROM transactions WHERE id = 'tx_bilt_1'").fetchone()
        assert tx["user_id"] == "usr_owner"
        assert tx["category_id"] == "cat_custom_coffee"
        assert tx["category_confidence"] == 100
        assert tx["user_note"] == "Morning latte"

        rule = migrated.execute(
            "SELECT * FROM merchant_rules WHERE user_id = 'usr_owner' AND merchant_key = 'blue bottle coffee'"
        ).fetchone()
        assert rule["category_id"] == "cat_custom_coffee"

        hist = migrated.execute(
            "SELECT * FROM swipe_history WHERE user_id = 'usr_owner'"
        ).fetchall()
        assert len(hist) == 1
        assert migrated.execute("PRAGMA foreign_key_check;").fetchall() == []


def test_email_service_brevo_and_resend_https_delivery(monkeypatch):
    from app.services.email_service import send_login_passcode

    captured: list[tuple[str, dict, dict]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(
            (str(request.url), dict(request.headers), json.loads(request.content.decode("utf-8")))
        )
        return httpx.Response(201, json={"messageId": "msg_123"})

    transport = httpx.MockTransport(handler)
    with httpx.Client(transport=transport) as mock_http:
        # 1. Brevo HTTPS API
        monkeypatch.setattr(settings, "owner_email", "michaelbolu@gmail.com")
        monkeypatch.setattr(settings, "brevo_api_key", "xkeysib-test-key")
        monkeypatch.setattr(settings, "resend_api_key", "")
        monkeypatch.setattr(settings, "email_from", "michaelbolu@gmail.com")
        monkeypatch.setattr(settings, "smtp_host", "")

        ch = send_login_passcode(
            "michaelbolu@gmail.com", "654321", 10, http_client=mock_http
        )
        assert ch == "brevo"
        url, headers, body = captured[-1]
        assert url == "https://api.brevo.com/v3/smtp/email"
        assert headers.get("api-key") == "xkeysib-test-key"
        assert body["sender"]["email"] == "michaelbolu@gmail.com"
        assert body["to"] == [{"email": "michaelbolu@gmail.com"}]
        assert "654321" in body["subject"]

        # 2. Resend HTTPS API
        monkeypatch.setattr(settings, "brevo_api_key", "")
        monkeypatch.setattr(settings, "resend_api_key", "re_test_key")
        monkeypatch.setattr(settings, "email_from", "")
        ch2 = send_login_passcode(
            "michaelbolu@gmail.com", "112233", 10, http_client=mock_http
        )
        assert ch2 == "resend"
        url2, headers2, body2 = captured[-1]
        assert url2 == "https://api.resend.com/emails"
        assert headers2.get("authorization") == "Bearer re_test_key"
        assert body2["to"] == ["michaelbolu@gmail.com"]
        assert "onboarding@resend.dev" in body2["from"]
        assert "112233" in body2["subject"]


def test_recurring_bills_detection_price_hikes_overrides_and_isolation(tmp_path, monkeypatch):
    from datetime import date, timedelta

    db_file = tmp_path / "recurring.db"
    monkeypatch.setattr(settings, "db_path", str(db_file))
    monkeypatch.setattr(settings, "owner_email", "alice@example.com")
    monkeypatch.setattr(settings, "auth_required", True)
    monkeypatch.setattr(settings, "plaid_env", "sandbox")
    monkeypatch.setattr(settings, "allow_console_otp", True)
    monkeypatch.setattr(settings, "brevo_api_key", "")
    monkeypatch.setattr(settings, "resend_api_key", "")
    monkeypatch.setattr(settings, "smtp_host", "")
    monkeypatch.setattr(settings, "session_secret", "recurring-session-secret")
    monkeypatch.setattr(settings, "encryption_key", "recurring-encryption-key")
    reset_all_rate_limiters()
    init_db(str(db_file))

    today = date.today()

    def days_ago(n: int) -> str:
        return (today - timedelta(days=n)).isoformat()

    with get_db(str(db_file)) as conn:
        conn.execute(
            """
            INSERT INTO institutions (
                id, user_id, provider_item_id, provider_institution_id, name,
                provider_type, provider_access_token, status, created_at
            )
            VALUES ('inst_1', 'usr_owner', 'item_1', 'bilt', 'Bilt', 'plaid', '', 'connected', '2026-01-01T00:00:00+00:00')
            """
        )
        conn.execute(
            """
            INSERT INTO accounts (
                id, user_id, institution_id, provider_account_id, name, mask, type, subtype, current_balance, is_active
            )
            VALUES ('acc_1', 'usr_owner', 'inst_1', 'pacc_1', 'Bilt Mastercard', '4821', 'credit', 'credit card', 2600.0, 1)
            """
        )

        # Resolve owner's default categories
        cats = {
            r["name"]: r["id"]
            for r in conn.execute("SELECT id, name FROM categories WHERE user_id = 'usr_owner'").fetchall()
        }
        cat_home = cats["Home"]
        cat_other = cats["Other"]
        cat_rest = cats["Restaurants"]
        cat_groc = cats["Groceries"]

        txs = [
            # 1. Netflix — monthly subscription with price hike ($15.49 -> $17.99)
            ("tx_nf_1", days_ago(95), "Netflix", "NETFLIX.COM", 15.49, cat_other, 0),
            ("tx_nf_2", days_ago(65), "Netflix", "NETFLIX.COM", 15.49, cat_other, 0),
            ("tx_nf_3", days_ago(35), "Netflix", "NETFLIX.COM", 15.49, cat_other, 0),
            ("tx_nf_4", days_ago(5), "Netflix", "NETFLIX.COM", 17.99, cat_other, 0),
            # 2. Bilt Rent — monthly housing ($2,450 fixed)
            ("tx_rent_1", days_ago(70), "Bilt Rent", "BILT REWARDS RENT", 2450.00, cat_home, 0),
            ("tx_rent_2", days_ago(40), "Bilt Rent", "BILT REWARDS RENT", 2450.00, cat_home, 0),
            ("tx_rent_3", days_ago(10), "Bilt Rent", "BILT REWARDS RENT", 2450.00, cat_home, 0),
            # 3. PG&E Electric — variable monthly utility with big spike ($95 -> $104 -> $138)
            ("tx_pge_1", days_ago(72), "PG&E Electric", "PGE UTILITY BILL", 95.00, cat_home, 0),
            ("tx_pge_2", days_ago(42), "PG&E Electric", "PGE UTILITY BILL", 104.00, cat_home, 0),
            ("tx_pge_3", days_ago(12), "PG&E Electric", "PGE UTILITY BILL", 138.00, cat_home, 0),
            # 4. Amazon Prime — annual subscription ($139/yr)
            ("tx_prime_1", days_ago(385), "Amazon Prime", "AMAZON PRIME MEMBERSHIP", 139.00, cat_other, 0),
            ("tx_prime_2", days_ago(20), "Amazon Prime", "AMAZON PRIME MEMBERSHIP", 139.00, cat_other, 0),
            # 5. Old Gym — possibly ended (last charged 90 days ago)
            ("tx_gym_1", days_ago(150), "Equinox Gym", "EQUINOX MEMBERSHIP", 210.00, cat_other, 0),
            ("tx_gym_2", days_ago(120), "Equinox Gym", "EQUINOX MEMBERSHIP", 210.00, cat_other, 0),
            ("tx_gym_3", days_ago(90), "Equinox Gym", "EQUINOX MEMBERSHIP", 210.00, cat_other, 0),
            # 6. False positives that MUST be ignored:
            #    - Irregular coffee shop
            ("tx_cof_1", days_ago(18), "Blue Bottle Coffee", "BLUE BOTTLE", 7.85, cat_rest, 0),
            ("tx_cof_2", days_ago(14), "Blue Bottle Coffee", "BLUE BOTTLE", 14.20, cat_rest, 0),
            ("tx_cof_3", days_ago(11), "Blue Bottle Coffee", "BLUE BOTTLE", 6.50, cat_rest, 0),
            ("tx_cof_4", days_ago(4), "Blue Bottle Coffee", "BLUE BOTTLE", 22.00, cat_rest, 0),
            #    - Irregular groceries with noisy weekly gaps
            ("tx_tj_1", days_ago(20), "Trader Joe's", "TRADER JOES", 93.45, cat_groc, 0),
            ("tx_tj_2", days_ago(13), "Trader Joe's", "TRADER JOES", 51.10, cat_groc, 0),
            ("tx_tj_3", days_ago(6), "Trader Joe's", "TRADER JOES", 118.90, cat_groc, 0),
            #    - Autopay noise
            ("tx_pay_1", days_ago(68), "AUTOMATIC PAYMENT - THANK", "AUTOMATIC PAYMENT", 1800.00, cat_other, 0),
            ("tx_pay_2", days_ago(38), "AUTOMATIC PAYMENT - THANK", "AUTOMATIC PAYMENT", 1800.00, cat_other, 0),
            ("tx_pay_3", days_ago(8), "AUTOMATIC PAYMENT - THANK", "AUTOMATIC PAYMENT", 1800.00, cat_other, 0),
            #    - Transfer excluded
            ("tx_tr_1", days_ago(64), "Internal Savings", "TRANSFER", 500.00, cat_other, 1),
            ("tx_tr_2", days_ago(34), "Internal Savings", "TRANSFER", 500.00, cat_other, 1),
            ("tx_tr_3", days_ago(4), "Internal Savings", "TRANSFER", 500.00, cat_other, 1),
        ]

        for tid, dt_str, merch, raw, amt, cid, is_tr in txs:
            conn.execute(
                """
                INSERT INTO transactions (
                    id, user_id, account_id, provider_tx_id, date, posted_date,
                    merchant_name, raw_description, amount, payment_channel,
                    category_id, category_confidence, is_pending, is_transfer
                )
                VALUES (?, 'usr_owner', 'acc_1', ?, ?, ?, ?, ?, ?, 'card', ?, 100, 0, ?)
                """,
                (tid, f"p_{tid}", dt_str, dt_str, merch, raw, amt, cid, is_tr),
            )

    sent: dict[str, str] = {}
    monkeypatch.setattr(
        auth_router,
        "send_login_passcode",
        lambda to_email, code, ttl_minutes: sent.__setitem__(to_email, code) or "console",
    )

    with TestClient(app) as alice, TestClient(app) as bob:
        # Unauthenticated blocked
        assert alice.get("/api/recurring").status_code == 401

        # Sign in Alice
        reset_all_rate_limiters()
        assert alice.post("/api/auth/request-code", json={"email": "alice@example.com"}).status_code == 200
        assert (
            alice.post(
                "/api/auth/verify-code",
                json={"email": "alice@example.com", "code": sent["alice@example.com"]},
            ).status_code
            == 200
        )

        res = alice.get("/api/recurring")
        assert res.status_code == 200
        data = res.json()

        active_by_name = {item["merchant_name"]: item for item in data["items"]}
        inactive_by_name = {item["merchant_name"]: item for item in data["inactive_items"]}

        # Exact expected active recurring bills (and zero false positives)
        assert set(active_by_name.keys()) == {"Netflix", "Bilt Rent", "PG&E Electric", "Amazon Prime"}
        assert set(inactive_by_name.keys()) == {"Equinox Gym"}
        assert data["active_count"] == 4
        assert data["price_increase_count"] == 2  # Netflix + PG&E Electric

        nf = active_by_name["Netflix"]
        assert nf["cadence"] == "monthly"
        assert nf["kind"] == "subscription"
        assert nf["is_variable"] is False
        assert nf["latest_amount"] == 17.99
        assert nf["previous_amount"] == 15.49
        assert nf["price_increased"] is True
        assert nf["price_delta"] == 2.5
        assert nf["price_delta_percent"] == 16.1
        assert nf["monthly_cost"] == 17.99
        assert nf["annual_cost"] == round(17.99 * 12, 2)
        assert len(nf["recent_charges"]) == 4

        rent = active_by_name["Bilt Rent"]
        assert rent["kind"] == "housing"
        assert rent["monthly_cost"] == 2450.00
        assert rent["price_increased"] is False

        pge = active_by_name["PG&E Electric"]
        assert pge["kind"] == "utility"
        assert pge["is_variable"] is True
        assert pge["price_increased"] is True

        prime = active_by_name["Amazon Prime"]
        assert prime["cadence"] == "annual"
        assert prime["annual_cost"] == 139.00
        assert prime["monthly_cost"] == round(139.00 / 12.0, 2)

        # Monthly & annual totals exclude possibly_ended Equinox Gym
        expected_monthly = round(sum(it["monthly_cost"] for it in data["items"]), 2)
        assert data["monthly_total"] == expected_monthly

        # Dismissing Netflix removes it from active totals and moves it to dismissed_items
        dismissed = alice.post(
            "/api/recurring/override", json={"merchant_key": nf["merchant_key"], "status": "dismissed"}
        )
        assert dismissed.status_code == 200
        ddata = dismissed.json()
        assert ddata["active_count"] == 3
        assert ddata["monthly_total"] == round(expected_monthly - 17.99, 2)
        assert [it["merchant_name"] for it in ddata["dismissed_items"]] == ["Netflix"]

        # Restoring Netflix brings it back
        restored = alice.post(
            "/api/recurring/override", json={"merchant_key": nf["merchant_key"], "status": "auto"}
        )
        assert restored.status_code == 200
        assert restored.json()["active_count"] == 4

        # Multi-user isolation: Bob sees zero of Alice's recurring bills
        assert (
            alice.post(
                "/api/admin/users",
                json={"email": "bob@example.com", "display_name": "Bob", "role": "member"},
            ).status_code
            == 201
        )
        reset_all_rate_limiters()
        assert bob.post("/api/auth/request-code", json={"email": "bob@example.com"}).status_code == 200
        assert (
            bob.post(
                "/api/auth/verify-code",
                json={"email": "bob@example.com", "code": sent["bob@example.com"]},
            ).status_code
            == 200
        )
        bob_rec = bob.get("/api/recurring").json()
        assert bob_rec["active_count"] == 0
        assert bob_rec["monthly_total"] == 0.0
        assert bob_rec["items"] == []


def test_rigid_paired_transfers_cross_account_same_card_and_manual_overrides(
    client: TestClient,
):
    """Verify Option B pure rigid 1-to-1 transfer & same-card perk offset pairing end-to-end."""
    with get_db() as conn:
        cat_other = conn.execute(
            "SELECT id FROM categories WHERE user_id = 'usr_owner' AND is_default_other = 1"
        ).fetchone()["id"]
        cat_travel = conn.execute(
            "SELECT id FROM categories WHERE user_id = 'usr_owner' AND name = 'Travel'"
        ).fetchone()["id"]
        cat_shop = conn.execute(
            "SELECT id FROM categories WHERE user_id = 'usr_owner' AND name = 'Shopping'"
        ).fetchone()["id"]

        # Two separate institutions: Chase (Checking) and American Express (Amex Platinum)
        conn.execute(
            """
            INSERT INTO institutions (
                id, user_id, provider_item_id, provider_institution_id, name,
                provider_type, status, created_at
            )
            VALUES
                ('inst_chase', 'usr_owner', 'item_chase', 'ins_chase', 'Chase', 'plaid', 'connected', '2026-01-01T00:00:00Z'),
                ('inst_amex', 'usr_owner', 'item_amex', 'ins_amex', 'American Express', 'plaid', 'connected', '2026-01-01T00:00:00Z')
            """
        )
        conn.execute(
            """
            INSERT INTO accounts (
                id, user_id, institution_id, provider_account_id, name, mask, type, subtype, current_balance
            )
            VALUES
                ('acc_chk', 'usr_owner', 'inst_chase', 'pa_chk', 'Chase Checking', '4410', 'depository', 'checking', 6200.00),
                ('acc_amex', 'usr_owner', 'inst_amex', 'pa_amex', 'Amex Platinum', '1008', 'credit', 'credit card', 945.00)
            """
        )

        rows = [
            # 1. Cross-account payment pair (2 days apart, within ±7d) -> MUST pair as cross_account
            ("tx_pay_out", "acc_chk", "2026-12-01", "AMEX EPAYMENT", "ACH DEBIT AMEX EPAYMENT", 1200.00, "ach", "LOAN_PAYMENTS", "LOAN_PAYMENTS_CREDIT_CARD_PAYMENT", cat_other),
            ("tx_pay_in", "acc_amex", "2026-12-03", "ONLINE PAYMENT - THANK YOU", "ONLINE PAYMENT - THANK YOU", -1200.00, "ach", "LOAN_PAYMENTS", "LOAN_PAYMENTS_CREDIT_CARD_PAYMENT", cat_other),
            # 2. Same-card Amex CLEAR perk offset (14 days apart, within 30d; Plaid tags credit as INCOME) -> MUST pair as same_card_offset
            ("tx_clear_charge", "acc_amex", "2026-11-15", "CLEAR *CLEARME.COM", "CLEAR *CLEARME.COM NY", 209.00, "card", "TRAVEL", "TRAVEL_OTHER_TRAVEL", cat_travel),
            ("tx_clear_credit", "acc_amex", "2026-11-29", "AMEX CLEAR CREDIT", "AMEX CLEAR CREDIT", -209.00, "card", "INCOME", "INCOME_OTHER_INCOME", cat_other),
            # 3. Same-card perk offset at +29 days (inside 30d window) -> MUST pair as same_card_offset
            ("tx_29d_charge", "acc_amex", "2026-10-10", "United Airlines", "UNITED AIRLINES FEE", 100.00, "card", "TRAVEL", "TRAVEL_FLIGHTS", cat_travel),
            ("tx_29d_credit", "acc_amex", "2026-11-08", "AMEX Airline Credit", "AMEX AIRLINE FEE REIMBURSEMENT", -100.00, "card", "TRANSFER_IN", "TRANSFER_IN_OTHER", cat_other),
            # 4. Same-card perk offset at +35 days (outside 30d window) -> MUST NOT auto-pair
            ("tx_35d_charge", "acc_amex", "2026-09-01", "Digital Sub", "NYTIMES SUBSCRIPTION", 20.00, "card", "ENTERTAINMENT", "ENTERTAINMENT_OTHER", cat_other),
            ("tx_35d_credit", "acc_amex", "2026-10-06", "Amex Digital Credit", "PLATINUM DIGITAL ENTERTAINMENT CREDIT", -20.00, "card", "INCOME", "INCOME_OTHER_INCOME", cat_other),
            # 5. Partial perk credit ($75 Saks purchase + -$50 Saks credit) -> NEITHER marked transfer; net = $25
            ("tx_saks_buy", "acc_amex", "2026-12-05", "Saks Fifth Avenue", "SAKS FIFTH AVENUE ONLINE", 75.00, "card", "GENERAL_MERCHANDISE", "GENERAL_MERCHANDISE_DEPARTMENT_STORES", cat_shop),
            ("tx_saks_credit", "acc_amex", "2026-12-09", "Shop Saks with Platinum", "SHOP SAKS WITH PLATINUM", -50.00, "card", "INCOME", "INCOME_OTHER_INCOME", cat_shop),
            # 6. Unpaired checking outflow to an unlinked card (Option B) -> MUST stay is_transfer = False
            ("tx_unlinked_bilt", "acc_chk", "2026-12-04", "Bilt Card Payment", "ACH PAYMENT BILT CARD", 850.00, "ach", "LOAN_PAYMENTS", "LOAN_PAYMENTS_CREDIT_CARD_PAYMENT", cat_other),
            # 7. Unlinked bill payment on Amex matching a random purchase amount -> MUST NOT pair as same_card_offset!
            ("tx_hotel_buy", "acc_amex", "2026-12-02", "Boutique Hotel", "BOUTIQUE HOTEL STAY", 333.00, "card", "TRAVEL", "TRAVEL_LODGING", cat_travel),
            ("tx_unlinked_amex_pay", "acc_amex", "2026-12-06", "ONLINE PAYMENT - THANK YOU", "ONLINE PAYMENT - THANK YOU", -333.00, "ach", "LOAN_PAYMENTS", "LOAN_PAYMENTS_CREDIT_CARD_PAYMENT", cat_other),
            # 8. Same-depository reversal -> MUST pair as same_account_offset
            ("tx_chk_err", "acc_chk", "2026-12-07", "Gym Auto Debit", "ACH DEBIT EQUINOX", 140.00, "ach", "PERSONAL_CARE", "PERSONAL_CARE_GYMS", cat_other),
            ("tx_chk_rev", "acc_chk", "2026-12-10", "Gym Auto Debit Reversal", "ACH REVERSAL EQUINOX", -140.00, "ach", "TRANSFER_IN", "TRANSFER_IN_OTHER", cat_other),
        ]
        for tid, acc_id, dt, merch, raw, amt, chan, bcode, blabel, cid in rows:
            conn.execute(
                """
                INSERT INTO transactions (
                    id, user_id, account_id, provider_tx_id, date, posted_date,
                    merchant_name, raw_description, amount, payment_channel,
                    bank_category_code, bank_category_label,
                    category_id, category_confidence, is_pending, is_transfer
                )
                VALUES (?, 'usr_owner', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 90, 0, 0)
                """,
                (tid, acc_id, f"p_{tid}", dt, dt, merch, raw, amt, chan, bcode, blabel, cid),
            )

    # Trigger reconciliation via API
    rec_res = client.post("/api/transactions/reconcile-transfers")
    assert rec_res.status_code == 200
    rec = rec_res.json()
    assert rec["cross_account_pairs"] == 1
    assert rec["same_card_offset_pairs"] == 2  # CLEAR + 29-day airline credit
    assert rec["same_account_offset_pairs"] == 1  # Checking reversal
    assert rec["total_pairs"] == 4

    all_txs = client.get("/api/transactions?include_transfers=true&limit=100").json()["items"]
    by_id = {t["id"]: t for t in all_txs}

    # Verify cross-account pair symmetry & hydrated partner summary
    assert by_id["tx_pay_out"]["is_transfer"] is True
    assert by_id["tx_pay_out"]["transfer_match_type"] == "cross_account"
    assert by_id["tx_pay_out"]["transfer_pair_id"] == "tx_pay_in"
    assert by_id["tx_pay_out"]["transfer_partner"]["id"] == "tx_pay_in"
    assert by_id["tx_pay_out"]["transfer_partner"]["account_name"] == "Amex Platinum"
    assert by_id["tx_pay_in"]["is_transfer"] is True
    assert by_id["tx_pay_in"]["transfer_pair_id"] == "tx_pay_out"

    # Verify CLEAR +$209 <-> -$209 same-card offset pair
    assert by_id["tx_clear_charge"]["is_transfer"] is True
    assert by_id["tx_clear_charge"]["transfer_match_type"] == "same_card_offset"
    assert by_id["tx_clear_charge"]["transfer_pair_id"] == "tx_clear_credit"
    assert by_id["tx_clear_credit"]["is_transfer"] is True
    assert by_id["tx_clear_credit"]["transfer_pair_id"] == "tx_clear_charge"

    # Verify 29d paired, 35d NOT paired
    assert by_id["tx_29d_charge"]["is_transfer"] is True
    assert by_id["tx_29d_credit"]["is_transfer"] is True
    assert by_id["tx_35d_charge"]["is_transfer"] is False
    assert by_id["tx_35d_credit"]["is_transfer"] is False

    # Verify partial Saks perk NOT marked transfer, and net spending of Saks is +$25
    assert by_id["tx_saks_buy"]["is_transfer"] is False
    assert by_id["tx_saks_credit"]["is_transfer"] is False
    saks_list = client.get("/api/transactions?search=Saks").json()
    assert saks_list["total_count"] == 2
    assert saks_list["total_spend"] == 25.00

    # Verify Option B: unpaired checking payment & unlinked card bill payment stay visible
    assert by_id["tx_unlinked_bilt"]["is_transfer"] is False
    assert by_id["tx_hotel_buy"]["is_transfer"] is False
    assert by_id["tx_unlinked_amex_pay"]["is_transfer"] is False

    # Verify same-depository reversal paired
    assert by_id["tx_chk_err"]["is_transfer"] is True
    assert by_id["tx_chk_err"]["transfer_match_type"] == "same_account_offset"
    assert by_id["tx_chk_rev"]["transfer_pair_id"] == "tx_chk_err"

    # Default GET /api/transactions hides all 8 paired rows
    visible_ids = {t["id"] for t in client.get("/api/transactions?limit=100").json()["items"]}
    assert "tx_clear_charge" not in visible_ids
    assert "tx_clear_credit" not in visible_ids
    assert "tx_saks_buy" in visible_ids
    assert "tx_saks_credit" in visible_ids

    # Manual Unpair Both -> symmetrically restores both CLEAR rows AND locks them against re-pairing
    unpair_res = client.post("/api/transactions/tx_clear_charge/unpair")
    assert unpair_res.status_code == 200
    assert unpair_res.json()["is_transfer"] is False
    assert unpair_res.json()["transfer_pair_id"] is None
    assert unpair_res.json()["transfer_locked"] is True

    # Re-running reconciliation MUST respect the manual lock and NOT re-pair CLEAR
    client.post("/api/transactions/reconcile-transfers")
    after_rec = {
        t["id"]: t for t in client.get("/api/transactions?include_transfers=true&limit=100").json()["items"]
    }
    assert after_rec["tx_clear_charge"]["is_transfer"] is False
    assert after_rec["tx_clear_credit"]["is_transfer"] is False
    assert after_rec["tx_clear_credit"]["transfer_locked"] is True

    # Pair Candidates ranks the exact -$209 CLEAR credit first
    cand_res = client.get("/api/transactions/tx_clear_charge/pair-candidates")
    assert cand_res.status_code == 200
    cands = cand_res.json()
    assert len(cands) >= 1
    assert cands[0]["id"] == "tx_clear_credit"
    assert cands[0]["exact_amount_match"] is True
    assert cands[0]["days_apart"] == 14

    # Manual Pair re-links them symmetrically as 'manual' + locked
    pair_res = client.post(
        "/api/transactions/tx_clear_charge/pair",
        json={"partner_tx_id": "tx_clear_credit"},
    )
    assert pair_res.status_code == 200
    paired = pair_res.json()
    assert paired["is_transfer"] is True
    assert paired["transfer_match_type"] == "manual"
    assert paired["transfer_pair_id"] == "tx_clear_credit"
    assert paired["transfer_partner"]["id"] == "tx_clear_credit"

    # Toggling is_transfer=False via PATCH symmetrically unpairs BOTH halves
    patch_res = client.patch("/api/transactions/tx_clear_credit", json={"is_transfer": False})
    assert patch_res.status_code == 200
    assert patch_res.json()["is_transfer"] is False
    after_patch = {
        t["id"]: t for t in client.get("/api/transactions?include_transfers=true&limit=100").json()["items"]
    }
    assert after_patch["tx_clear_charge"]["is_transfer"] is False
    assert after_patch["tx_clear_charge"]["transfer_pair_id"] is None

    # Unlinking Chase Checking immediately unmarks the orphaned Amex -$1,200 payment half!
    del_res = client.delete("/api/accounts/inst_chase")
    assert del_res.status_code == 204
    after_unlink = {
        t["id"]: t for t in client.get("/api/transactions?include_transfers=true&limit=100").json()["items"]
    }
    assert "tx_pay_out" not in after_unlink
    assert after_unlink["tx_pay_in"]["is_transfer"] is False
    assert after_unlink["tx_pay_in"]["transfer_pair_id"] is None

    # Multi-user isolation: another user's opposite-amount tx can NEVER auto-pair or manually pair
    with get_db() as conn:
        conn.execute(
            """
            INSERT INTO users (id, email, display_name, role, is_active, session_version, created_at)
            VALUES ('usr_other', 'other@example.com', 'Other', 'member', 1, 1, '2026-01-01T00:00:00Z')
            """
        )
        conn.execute(
            "INSERT INTO categories VALUES ('cat_usr_other', 'usr_other', 'Other', '#64748B', 1, 1)"
        )
        conn.execute(
            """
            INSERT INTO institutions (
                id, user_id, provider_item_id, provider_institution_id, name, provider_type, status, created_at
            )
            VALUES ('inst_other', 'usr_other', 'item_other', 'ins_chase', 'Chase', 'plaid', 'connected', '2026-01-01T00:00:00Z')
            """
        )
        conn.execute(
            """
            INSERT INTO accounts (
                id, user_id, institution_id, provider_account_id, name, mask, type, subtype, current_balance
            )
            VALUES ('acc_other_chk', 'usr_other', 'inst_other', 'pa_other', 'Other Checking', '9999', 'depository', 'checking', 5000.0)
            """
        )
        conn.execute(
            """
            INSERT INTO transactions (
                id, user_id, account_id, provider_tx_id, date, posted_date,
                merchant_name, raw_description, amount, payment_channel,
                bank_category_code, bank_category_label,
                category_id, category_confidence, is_pending, is_transfer
            )
            VALUES (
                'tx_other_user_pay', 'usr_other', 'acc_other_chk', 'p_other_1', '2026-12-03', '2026-12-03',
                'AMEX EPAYMENT', 'AMEX EPAYMENT', 1200.00, 'ach',
                'LOAN_PAYMENTS', 'LOAN_PAYMENTS_CREDIT_CARD_PAYMENT',
                'cat_usr_other', 90, 0, 0
            )
            """
        )

    client.post("/api/transactions/reconcile-transfers")
    after_iso = {
        t["id"]: t for t in client.get("/api/transactions?include_transfers=true&limit=100").json()["items"]
    }
    assert after_iso["tx_pay_in"]["is_transfer"] is False
    cross_pair = client.post(
        "/api/transactions/tx_pay_in/pair", json={"partner_tx_id": "tx_other_user_pay"}
    )
    assert cross_pair.status_code == 404


def test_startup_migration_reconciles_existing_synced_transactions(tmp_path):
    """Upgrading a pre-pairing SQLite DB adds pairing columns and reconciles already-synced rows."""
    db_file = tmp_path / "legacy_railway.db"
    conn = sqlite3.connect(str(db_file))
    try:
        # Simulate an existing multi-user Railway DB BEFORE transfer_pair_id / app_meta existed
        conn.executescript(
            """
            CREATE TABLE users (
                id TEXT PRIMARY KEY, email TEXT UNIQUE NOT NULL, display_name TEXT NOT NULL DEFAULT '',
                role TEXT NOT NULL DEFAULT 'member', is_active INTEGER NOT NULL DEFAULT 1,
                session_version INTEGER NOT NULL DEFAULT 1, created_at TEXT NOT NULL, last_login_at TEXT
            );
            CREATE TABLE institutions (
                id TEXT PRIMARY KEY, user_id TEXT NOT NULL, provider_item_id TEXT UNIQUE NOT NULL,
                provider_institution_id TEXT NOT NULL, name TEXT NOT NULL, provider_type TEXT NOT NULL DEFAULT 'plaid',
                provider_access_token TEXT NOT NULL DEFAULT '', status TEXT NOT NULL DEFAULT 'connected',
                error_message TEXT NOT NULL DEFAULT '', sync_cursor TEXT, last_synced_at TEXT, created_at TEXT NOT NULL
            );
            CREATE TABLE accounts (
                id TEXT PRIMARY KEY, user_id TEXT NOT NULL, institution_id TEXT NOT NULL,
                provider_account_id TEXT NOT NULL, name TEXT NOT NULL, mask TEXT NOT NULL,
                type TEXT NOT NULL, subtype TEXT NOT NULL, current_balance REAL NOT NULL DEFAULT 0.0,
                is_active INTEGER NOT NULL DEFAULT 1
            );
            CREATE TABLE categories (
                id TEXT PRIMARY KEY, user_id TEXT NOT NULL, name TEXT NOT NULL, color TEXT NOT NULL,
                sort_order INTEGER NOT NULL DEFAULT 100, is_default_other INTEGER NOT NULL DEFAULT 0
            );
            CREATE TABLE transactions (
                id TEXT PRIMARY KEY, user_id TEXT NOT NULL, account_id TEXT NOT NULL,
                provider_tx_id TEXT NOT NULL, date TEXT NOT NULL, posted_date TEXT,
                merchant_name TEXT NOT NULL, raw_description TEXT NOT NULL, amount REAL NOT NULL,
                payment_channel TEXT NOT NULL DEFAULT 'card', bank_category_code TEXT NOT NULL DEFAULT '',
                bank_category_label TEXT NOT NULL DEFAULT '', category_id TEXT NOT NULL,
                category_confidence INTEGER NOT NULL DEFAULT 50, rejected_category_ids TEXT NOT NULL DEFAULT '[]',
                last_reviewed_at TEXT, user_note TEXT NOT NULL DEFAULT '', is_pending INTEGER NOT NULL DEFAULT 0,
                is_transfer INTEGER NOT NULL DEFAULT 0
            );
            INSERT INTO users VALUES ('usr_owner', 'owner@example.com', 'Owner', 'admin', 1, 1, '2026-01-01T00:00:00Z', NULL);
            INSERT INTO categories VALUES ('cat_other', 'usr_owner', 'Other', '#64748B', 6, 1);
            INSERT INTO institutions VALUES ('inst_amex', 'usr_owner', 'item_1', 'ins_amex', 'American Express', 'plaid', '', 'connected', '', 'cur1', '2026-12-01', '2026-01-01');
            INSERT INTO accounts VALUES ('acc_amex', 'usr_owner', 'inst_amex', 'pa_1', 'Amex Platinum', '1008', 'credit', 'credit card', 500.0, 1);
            -- Legacy bug state: +$209 CLEAR visible (is_transfer=0), -$209 AMEX CLEAR CREDIT hidden (is_transfer=1),
            -- and -$50 partial Saks credit wrongly hidden (is_transfer=1).
            INSERT INTO transactions VALUES ('tx_clear_1', 'usr_owner', 'acc_amex', 'p1', '2026-12-01', '2026-12-02', 'CLEAR *CLEARME.COM', 'CLEAR *CLEARME.COM', 209.00, 'card', 'TRAVEL', 'TRAVEL_OTHER', 'cat_other', 90, '[]', NULL, '', 0, 0);
            INSERT INTO transactions VALUES ('tx_clear_2', 'usr_owner', 'acc_amex', 'p2', '2026-12-04', '2026-12-04', 'AMEX CLEAR CREDIT', 'AMEX CLEAR CREDIT', -209.00, 'card', 'INCOME', 'INCOME_OTHER', 'cat_other', 90, '[]', NULL, '', 0, 1);
            INSERT INTO transactions VALUES ('tx_saks_1', 'usr_owner', 'acc_amex', 'p3', '2026-12-05', '2026-12-05', 'Saks Fifth Avenue', 'SAKS', 75.00, 'card', 'SHOP', 'SHOP', 'cat_other', 90, '[]', NULL, '', 0, 0);
            INSERT INTO transactions VALUES ('tx_saks_2', 'usr_owner', 'acc_amex', 'p4', '2026-12-08', '2026-12-08', 'AMEX SAKS CREDIT', 'AMEX SAKS CREDIT', -50.00, 'card', 'INCOME', 'INCOME_OTHER', 'cat_other', 90, '[]', NULL, '', 0, 1);
            """
        )
        conn.commit()
    finally:
        conn.close()

    # Running init_db() upgrades schema AND reconciles existing synced rows in one pass
    init_db(str(db_file))

    with get_db(str(db_file)) as upgraded:
        rows = {
            r["id"]: dict(r)
            for r in upgraded.execute(
                "SELECT id, is_transfer, transfer_pair_id, transfer_match_type FROM transactions"
            ).fetchall()
        }
        assert rows["tx_clear_1"]["is_transfer"] == 1
        assert rows["tx_clear_1"]["transfer_pair_id"] == "tx_clear_2"
        assert rows["tx_clear_1"]["transfer_match_type"] == "same_card_offset"
        assert rows["tx_clear_2"]["is_transfer"] == 1
        assert rows["tx_clear_2"]["transfer_pair_id"] == "tx_clear_1"
        # Solo partial -$50 credit is un-hidden so net spend = $75 - $50 = $25!
        assert rows["tx_saks_1"]["is_transfer"] == 0
        assert rows["tx_saks_2"]["is_transfer"] == 0
        assert rows["tx_saks_2"]["transfer_pair_id"] is None
        meta = upgraded.execute(
            "SELECT value FROM app_meta WHERE key = 'rigid_transfer_pairing_v1'"
        ).fetchone()
        assert meta is not None


def test_no_duplicate_transfer_pairing_invariants(client: TestClient):
    """Guarantee strict 1-to-1 pairing: no transaction can ever be paired more than once."""
    with get_db() as conn:
        cat_other = conn.execute(
            "SELECT id FROM categories WHERE user_id = 'usr_owner' AND is_default_other = 1"
        ).fetchone()["id"]
        conn.execute(
            """
            INSERT INTO institutions (
                id, user_id, provider_item_id, provider_institution_id, name,
                provider_type, status, created_at
            )
            VALUES
                ('inst_c', 'usr_owner', 'item_c', 'ins_c', 'Chase', 'plaid', 'connected', '2026-01-01T00:00:00Z'),
                ('inst_a', 'usr_owner', 'item_a', 'ins_a', 'American Express', 'plaid', 'connected', '2026-01-01T00:00:00Z')
            """
        )
        conn.execute(
            """
            INSERT INTO accounts (
                id, user_id, institution_id, provider_account_id, name, mask, type, subtype, current_balance
            )
            VALUES
                ('acc_c', 'usr_owner', 'inst_c', 'pa_c', 'Chase Checking', '1111', 'depository', 'checking', 5000.0),
                ('acc_a', 'usr_owner', 'inst_a', 'pa_a', 'Amex Platinum', '2222', 'credit', 'credit card', 1000.0)
            """
        )

        rows = [
            # Case 1: TWO +$209 CLEAR charges and ONLY ONE -$209 CLEAR credit -> only closest pairs
            ("tx_dup_clear_old", "acc_a", "2026-12-01", "CLEAR *CLEARME.COM", "CLEAR *CLEARME.COM", 209.00, "card", "TRAVEL", "TRAVEL_OTHER"),
            ("tx_dup_clear_new", "acc_a", "2026-12-10", "CLEAR *CLEARME.COM", "CLEAR *CLEARME.COM", 209.00, "card", "TRAVEL", "TRAVEL_OTHER"),
            ("tx_dup_clear_cr", "acc_a", "2026-12-14", "AMEX CLEAR CREDIT", "AMEX CLEAR CREDIT", -209.00, "card", "INCOME", "INCOME_OTHER"),
            # Case 2: ONE +$100 airline charge and TWO -$100 credits -> only closest pairs
            ("tx_one_air_buy", "acc_a", "2026-11-10", "United Airlines", "UNITED AIRLINES", 100.00, "card", "TRAVEL", "TRAVEL_FLIGHTS"),
            ("tx_one_air_cr1", "acc_a", "2026-11-12", "AMEX Airline Credit", "AMEX UNITED CREDIT", -100.00, "card", "INCOME", "INCOME_OTHER"),
            ("tx_one_air_cr2", "acc_a", "2026-11-20", "AMEX Airline Credit", "AMEX UNITED CREDIT", -100.00, "card", "INCOME", "INCOME_OTHER"),
            # Case 3: TWO identical $500 cross-account payments & TWO -$500 receipts -> 2 disjoint 1-to-1 pairs
            ("tx_p500_out_1", "acc_c", "2026-12-01", "AMEX EPAYMENT", "AMEX EPAYMENT", 500.00, "ach", "LOAN_PAYMENTS", "LOAN_PAYMENTS_CREDIT_CARD_PAYMENT"),
            ("tx_p500_in_1", "acc_a", "2026-12-02", "ONLINE PAYMENT - THANK YOU", "ONLINE PAYMENT - THANK YOU", -500.00, "ach", "LOAN_PAYMENTS", "LOAN_PAYMENTS_CREDIT_CARD_PAYMENT"),
            ("tx_p500_out_2", "acc_c", "2026-12-04", "AMEX EPAYMENT", "AMEX EPAYMENT", 500.00, "ach", "LOAN_PAYMENTS", "LOAN_PAYMENTS_CREDIT_CARD_PAYMENT"),
            ("tx_p500_in_2", "acc_a", "2026-12-05", "ONLINE PAYMENT - THANK YOU", "ONLINE PAYMENT - THANK YOU", -500.00, "ach", "LOAN_PAYMENTS", "LOAN_PAYMENTS_CREDIT_CARD_PAYMENT"),
        ]
        for tid, acc, dt, merch, raw, amt, ch, bc, bl in rows:
            conn.execute(
                """
                INSERT INTO transactions (
                    id, user_id, account_id, provider_tx_id, date, posted_date,
                    merchant_name, raw_description, amount, payment_channel,
                    bank_category_code, bank_category_label,
                    category_id, category_confidence, is_pending, is_transfer
                )
                VALUES (?, 'usr_owner', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 90, 0, 0)
                """,
                (tid, acc, f"p_{tid}", dt, dt, merch, raw, amt, ch, bc, bl, cat_other),
            )

    rec = client.post("/api/transactions/reconcile-transfers").json()
    assert rec["cross_account_pairs"] == 2
    assert rec["same_card_offset_pairs"] == 2
    assert rec["total_pairs"] == 4

    by_id = {
        t["id"]: t
        for t in client.get("/api/transactions?include_transfers=true&limit=100").json()["items"]
    }

    # Case 1: Only the Dec 10 CLEAR pairs with Dec 14 credit; Dec 1 stays unpaired
    assert by_id["tx_dup_clear_new"]["is_transfer"] is True
    assert by_id["tx_dup_clear_new"]["transfer_pair_id"] == "tx_dup_clear_cr"
    assert by_id["tx_dup_clear_cr"]["transfer_pair_id"] == "tx_dup_clear_new"
    assert by_id["tx_dup_clear_old"]["is_transfer"] is False
    assert by_id["tx_dup_clear_old"]["transfer_pair_id"] is None

    # Case 2: Only Nov 12 credit pairs with Nov 10 charge; Nov 20 credit stays unpaired
    assert by_id["tx_one_air_buy"]["transfer_pair_id"] == "tx_one_air_cr1"
    assert by_id["tx_one_air_cr1"]["transfer_pair_id"] == "tx_one_air_buy"
    assert by_id["tx_one_air_cr2"]["is_transfer"] is False
    assert by_id["tx_one_air_cr2"]["transfer_pair_id"] is None

    # Case 3: Disjoint 1-to-1 $500 pairs
    assert by_id["tx_p500_out_1"]["transfer_pair_id"] == "tx_p500_in_1"
    assert by_id["tx_p500_in_1"]["transfer_pair_id"] == "tx_p500_out_1"
    assert by_id["tx_p500_out_2"]["transfer_pair_id"] == "tx_p500_in_2"
    assert by_id["tx_p500_in_2"]["transfer_pair_id"] == "tx_p500_out_2"

    # Global strict 1-to-1 bijection invariant across all paired rows
    paired_rows = [t for t in by_id.values() if t["transfer_pair_id"] is not None]
    pair_targets = [t["transfer_pair_id"] for t in paired_rows]
    assert len(pair_targets) == len(set(pair_targets))  # zero duplicate targets
    for t in paired_rows:
        pid = t["transfer_pair_id"]
        assert pid != t["id"]
        assert by_id[pid]["transfer_pair_id"] == t["id"]

    # Manual duplicate-pairing MUST be rejected with HTTP 409 Conflict!
    dup_pair_res = client.post(
        "/api/transactions/tx_dup_clear_old/pair",
        json={"partner_tx_id": "tx_dup_clear_cr"},
    )
    assert dup_pair_res.status_code == 409

    # Candidate picker excludes already-paired rows and returns [] for an already-paired tx
    old_cands = client.get("/api/transactions/tx_dup_clear_old/pair-candidates").json()
    assert all(c["id"] != "tx_dup_clear_cr" for c in old_cands)
    assert client.get("/api/transactions/tx_dup_clear_new/pair-candidates").json() == []

    # Dynamic partner swap under UNIQUE index: adding a closer Dec 13 CLEAR charge swaps cleanly!
    with get_db() as conn:
        conn.execute(
            """
            INSERT INTO transactions (
                id, user_id, account_id, provider_tx_id, date, posted_date,
                merchant_name, raw_description, amount, payment_channel,
                bank_category_code, bank_category_label,
                category_id, category_confidence, is_pending, is_transfer
            )
            VALUES (
                'tx_dup_clear_closest', 'usr_owner', 'acc_a', 'p_closest', '2026-12-13', '2026-12-13',
                'CLEAR *CLEARME.COM', 'CLEAR *CLEARME.COM', 209.00, 'card',
                'TRAVEL', 'TRAVEL_OTHER', ?, 90, 0, 0
            )
            """,
            (cat_other,),
        )
    swap_res = client.post("/api/transactions/reconcile-transfers")
    assert swap_res.status_code == 200
    swapped = {
        t["id"]: t
        for t in client.get("/api/transactions?include_transfers=true&limit=100").json()["items"]
    }
    assert swapped["tx_dup_clear_closest"]["transfer_pair_id"] == "tx_dup_clear_cr"
    assert swapped["tx_dup_clear_cr"]["transfer_pair_id"] == "tx_dup_clear_closest"
    assert swapped["tx_dup_clear_new"]["is_transfer"] is False
    assert swapped["tx_dup_clear_new"]["transfer_pair_id"] is None

    # Locking one half via PATCH symmetrically locks BOTH halves so reconcile never splits them
    patch_lock = client.patch("/api/transactions/tx_dup_clear_closest", json={"is_transfer": True})
    assert patch_lock.status_code == 200
    with get_db() as conn:
        lock_states = {
            r["id"]: r["transfer_locked"]
            for r in conn.execute(
                "SELECT id, transfer_locked FROM transactions WHERE id IN ('tx_dup_clear_closest', 'tx_dup_clear_cr')"
            ).fetchall()
        }
    assert lock_states == {"tx_dup_clear_closest": 1, "tx_dup_clear_cr": 1}

    # Database-engine hard guarantees: raw SQL duplicate transfer_pair_id OR self-pair MUST fail!
    with pytest.raises(sqlite3.IntegrityError):
        with get_db() as conn:
            conn.execute(
                "UPDATE transactions SET transfer_pair_id = 'tx_dup_clear_cr' WHERE id = 'tx_dup_clear_old'"
            )
    with pytest.raises(sqlite3.IntegrityError):
        with get_db() as conn:
            conn.execute(
                "UPDATE transactions SET transfer_pair_id = 'tx_dup_clear_old' WHERE id = 'tx_dup_clear_old'"
            )


def test_income_auto_detection_transfer_exclusion_manual_overrides_and_summary(
    client: TestClient,
):
    """Verify Income labeling, source classification, transfer exclusion, manual overrides, and Cash Flow summary."""
    from datetime import date

    today = date.today()
    ym = f"{today.year:04d}-{today.month:02d}"
    d01 = f"{ym}-01"
    d02 = f"{ym}-02"
    d03 = f"{ym}-03"
    d04 = f"{ym}-04"
    d05 = f"{ym}-05"

    with get_db() as conn:
        cat_other = conn.execute(
            "SELECT id FROM categories WHERE user_id = 'usr_owner' AND is_default_other = 1"
        ).fetchone()["id"]
        cat_shop = conn.execute(
            "SELECT id FROM categories WHERE user_id = 'usr_owner' AND name = 'Shopping'"
        ).fetchone()["id"]

        conn.execute(
            """
            INSERT INTO institutions (
                id, user_id, provider_item_id, provider_institution_id, name,
                provider_type, status, created_at
            )
            VALUES
                ('inst_chk', 'usr_owner', 'item_chk', 'ins_chk', 'Chase', 'plaid', 'connected', '2026-01-01T00:00:00Z'),
                ('inst_card', 'usr_owner', 'item_card', 'ins_card', 'American Express', 'plaid', 'connected', '2026-01-01T00:00:00Z')
            """
        )
        conn.execute(
            """
            INSERT INTO accounts (
                id, user_id, institution_id, provider_account_id, name, mask, type, subtype, current_balance
            )
            VALUES
                ('acc_chk', 'usr_owner', 'inst_chk', 'pa_chk', 'Chase Checking', '1001', 'depository', 'checking', 9000.0),
                ('acc_sav', 'usr_owner', 'inst_chk', 'pa_sav', 'Chase Savings', '1002', 'depository', 'savings', 15000.0),
                ('acc_card', 'usr_owner', 'inst_card', 'pa_card', 'Amex Platinum', '2001', 'credit', 'credit card', 800.0)
            """
        )

        rows = [
            # --- True Income deposits on Checking/Savings (MUST auto-label as income) ---
            ("tx_inc_salary", "acc_chk", d01, "Gusto Payroll", "ACH DIRECT DEPOSIT GUSTO PAYROLL", -4000.00, "ach", "INCOME", "INCOME_WAGES", cat_other),
            ("tx_inc_bonus", "acc_chk", d02, "Annual Performance Bonus", "ACH DIRECT DEP Q4 BONUS", -1000.00, "ach", "INCOME", "INCOME_WAGES", cat_other),
            ("tx_inc_interest", "acc_sav", d03, "Savings Interest Paid", "MONTHLY APY INTEREST PAID", -45.00, "ach", "INCOME", "INCOME_INTEREST_EARNED", cat_other),
            ("tx_inc_tax", "acc_chk", d04, "IRS Tax Refund", "IRS TREAS 310 TAX REFUND", -255.00, "ach", "INCOME", "INCOME_TAX_REFUND", cat_other),
            ("tx_inc_side", "acc_chk", d04, "Stripe Payout", "STRIPE PAYOUT CONSULTING", -300.00, "ach", "TRANSFER_IN", "TRANSFER_IN_OTHER", cat_other),
            # --- Paired Internal Transfers (MUST ALWAYS be excluded from income!) ---
            ("tx_tr_out", "acc_chk", d02, "Transfer to Savings", "ONLINE TRANSFER TO SAVINGS 1002", 500.00, "ach", "TRANSFER_OUT", "TRANSFER_OUT_ACCOUNT_TRANSFER", cat_other),
            ("tx_tr_in", "acc_sav", d02, "Transfer from Checking", "ONLINE TRANSFER FROM CHECKING 1001", -500.00, "ach", "TRANSFER_IN", "TRANSFER_IN_ACCOUNT_TRANSFER", cat_other),
            ("tx_ccpay_out", "acc_chk", d03, "AMEX EPAYMENT", "ACH PAYMENT AMEX PLATINUM", 1200.00, "ach", "LOAN_PAYMENTS", "LOAN_PAYMENTS_CREDIT_CARD_PAYMENT", cat_other),
            ("tx_ccpay_in", "acc_card", d04, "ONLINE PAYMENT - THANK YOU", "ONLINE PAYMENT - THANK YOU", -1200.00, "ach", "LOAN_PAYMENTS", "LOAN_PAYMENTS_CREDIT_CARD_PAYMENT", cat_other),
            # --- Same-card Amex perk offset (MUST pair as transfer, NOT income!) ---
            ("tx_clear_out", "acc_card", d01, "CLEAR *CLEARME.COM", "CLEAR *CLEARME.COM", 209.00, "card", "TRAVEL", "TRAVEL_OTHER", cat_other),
            ("tx_clear_in", "acc_card", d03, "AMEX CLEAR CREDIT", "AMEX CLEAR CREDIT", -209.00, "card", "INCOME", "INCOME_OTHER_INCOME", cat_other),
            # --- Real expenses + partial credit card perk (MUST stay expense offset, NOT income!) ---
            ("tx_saks_buy", "acc_card", d02, "Saks Fifth Avenue", "SAKS FIFTH AVENUE", 200.00, "card", "GENERAL_MERCHANDISE", "GENERAL_MERCHANDISE", cat_shop),
            ("tx_saks_perk", "acc_card", d04, "Shop Saks with Platinum", "SHOP SAKS WITH PLATINUM", -50.00, "card", "INCOME", "INCOME_OTHER_INCOME", cat_shop),
            ("tx_grocery", "acc_card", d03, "Trader Joe's", "TRADER JOES", 150.00, "card", "FOOD_AND_DRINK", "FOOD_AND_DRINK_GROCERIES", cat_other),
            # --- Unpaired checking internal-transfer text (MUST NOT auto-label as income) ---
            ("tx_unpaired_tr", "acc_chk", d05, "External Savings Transfer", "INTERNAL TRANSFER FROM BROKERAGE", -400.00, "ach", "TRANSFER_IN", "TRANSFER_IN_ACCOUNT_TRANSFER", cat_other),
            # --- Unpaired credit card bill payment (MUST NOT auto-label as income) ---
            ("tx_unpaired_ccpay", "acc_card", d05, "ONLINE PAYMENT - THANK YOU", "ONLINE PAYMENT - THANK YOU", -800.00, "ach", "LOAN_PAYMENTS", "LOAN_PAYMENTS_CREDIT_CARD_PAYMENT", cat_other),
        ]
        for tid, acc, dt, merch, raw, amt, ch, bc, bl, cid in rows:
            conn.execute(
                """
                INSERT INTO transactions (
                    id, user_id, account_id, provider_tx_id, date, posted_date,
                    merchant_name, raw_description, amount, payment_channel,
                    bank_category_code, bank_category_label,
                    category_id, category_confidence, is_pending, is_transfer
                )
                VALUES (?, 'usr_owner', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 40, 0, 0)
                """,
                (tid, acc, f"p_{tid}", dt, dt, merch, raw, amt, ch, bc, bl, cid),
            )

    # Run transfer pairing + income reconciliation
    rec = client.post("/api/transactions/reconcile-transfers")
    assert rec.status_code == 200
    assert rec.json()["total_pairs"] == 3  # Savings transfer + CC payment + CLEAR offset

    # 1. Verify Income view shows ONLY the 5 real income deposits (zero internal transfers, zero card perks!)
    inc_list = client.get("/api/transactions?tx_type=income&limit=100").json()
    inc_by_id = {t["id"]: t for t in inc_list["items"]}
    assert set(inc_by_id.keys()) == {
        "tx_inc_salary",
        "tx_inc_bonus",
        "tx_inc_interest",
        "tx_inc_tax",
        "tx_inc_side",
    }
    assert inc_by_id["tx_inc_salary"]["income_source"] == "salary"
    assert inc_by_id["tx_inc_salary"]["income_source_label"] == "Salary / Payroll"
    assert inc_by_id["tx_inc_bonus"]["income_source"] == "bonus"
    assert inc_by_id["tx_inc_interest"]["income_source"] == "interest"
    assert inc_by_id["tx_inc_tax"]["income_source"] == "reimbursement"
    assert inc_by_id["tx_inc_side"]["income_source"] == "side_income"
    assert inc_list["total_income"] == 5600.00  # 4000 + 1000 + 45 + 255 + 300

    # Filter Income by source
    salary_only = client.get("/api/transactions?tx_type=income&income_source=salary").json()
    assert salary_only["total_count"] == 1
    assert salary_only["total_income"] == 4000.00

    # Even with include_transfers=true, tx_type=income strictly excludes internal transfers!
    inc_even_with_tr = client.get(
        "/api/transactions?tx_type=income&include_transfers=true&limit=100"
    ).json()
    assert inc_even_with_tr["total_count"] == 5

    # 2. Verify Swipe Review Queue excludes all Income transactions (even though confidence=40)
    queue_ids = {
        c["transaction"]["id"]
        for c in client.get("/api/transactions/review-queue?limit=50").json()["items"]
    }
    assert not (queue_ids & set(inc_by_id.keys()))
    assert "tx_grocery" in queue_ids

    # 3. Verify Overview Summary math (Income vs Spending vs Net Cash Flow vs Savings Rate)
    # Remove the two unpaired negative non-income test rows first? Wait: check exact net spending:
    # Unpaired expenses = 200 (Saks) - 50 (Saks perk) + 150 (TJ) - 400 (unpaired tr) - 800 (unpaired ccpay) = -900.
    # Let's check exact values AND then test summary after manually marking those two as transfers!
    summary = client.get("/api/summary?period=this_month").json()
    assert summary["total_income"] == 5600.00
    assert summary["income_count"] == 5
    assert summary["net_cash_flow"] == round(5600.00 - summary["total_spend"], 2)
    by_src = {item["source"]: item for item in summary["by_income_source"]}
    assert by_src["salary"]["total"] == 4000.00
    assert by_src["bonus"]["total"] == 1000.00
    assert by_src["interest"]["total"] == 45.00
    assert by_src["reimbursement"]["total"] == 255.00
    assert by_src["side_income"]["total"] == 300.00

    # Mark the two unpaired external transfers manually as transfers -> spend becomes cleanly $300 ($200 - $50 + $150)
    assert client.patch("/api/transactions/tx_unpaired_tr", json={"is_transfer": True}).status_code == 200
    assert client.patch("/api/transactions/tx_unpaired_ccpay", json={"is_transfer": True}).status_code == 200
    clean_summary = client.get("/api/summary?period=this_month").json()
    assert clean_summary["total_spend"] == 300.00
    assert clean_summary["total_income"] == 5600.00
    assert clean_summary["net_cash_flow"] == 5300.00
    assert clean_summary["savings_rate"] == round((5300.00 / 5600.00) * 100.0, 1)

    # 4. Verify manual overrides & mutual exclusion with internal transfers:
    # Cannot set both is_transfer=True and is_income=True
    bad = client.patch(
        "/api/transactions/tx_inc_side", json={"is_transfer": True, "is_income": True}
    )
    assert bad.status_code == 400

    # Manually relabeling tx_inc_side -> other_income + unmarking tx_inc_tax -> locked against re-reconcile
    relabel = client.patch(
        "/api/transactions/tx_inc_side", json={"is_income": True, "income_source": "other_income"}
    )
    assert relabel.status_code == 200
    assert relabel.json()["income_source"] == "other_income"
    assert relabel.json()["income_locked"] is True

    unmark = client.patch("/api/transactions/tx_inc_tax", json={"is_income": False})
    assert unmark.status_code == 200
    assert unmark.json()["is_income"] is False
    assert unmark.json()["income_locked"] is True

    # Re-running reconciliation preserves both manual income locks
    client.post("/api/transactions/reconcile-transfers")
    after_rec_inc = {
        t["id"]: t for t in client.get("/api/transactions?tx_type=income&limit=100").json()["items"]
    }
    assert "tx_inc_tax" not in after_rec_inc
    assert after_rec_inc["tx_inc_side"]["income_source"] == "other_income"

    # Labeling a paired transfer (tx_tr_in) as Income symmetrically unpairs BOTH halves first!
    conv = client.patch(
        "/api/transactions/tx_tr_in", json={"is_income": True, "income_source": "side_income"}
    )
    assert conv.status_code == 200
    assert conv.json()["is_income"] is True
    assert conv.json()["is_transfer"] is False
    assert conv.json()["transfer_pair_id"] is None
    all_after_conv = {
        t["id"]: t
        for t in client.get("/api/transactions?tx_type=all&include_transfers=true&limit=100").json()["items"]
    }
    assert all_after_conv["tx_tr_out"]["is_transfer"] is False
    assert all_after_conv["tx_tr_out"]["transfer_pair_id"] is None

    # Pairing an income transaction (tx_tr_in) back with tx_tr_out immediately clears is_income!
    re_pair = client.post("/api/transactions/tx_tr_in/pair", json={"partner_tx_id": "tx_tr_out"})
    assert re_pair.status_code == 200
    assert re_pair.json()["is_transfer"] is True
    assert re_pair.json()["is_income"] is False
    assert re_pair.json()["income_source"] == ""


def test_edit_category_apply_to_all_same_merchant_expenses(client: TestClient):
    """Verify checkbox to apply a category change to all other expenses from the same merchant + future syncs."""
    with get_db() as conn:
        cat_groc = conn.execute(
            "SELECT id FROM categories WHERE user_id = 'usr_owner' AND name = 'Groceries'"
        ).fetchone()["id"]
        cat_shop = conn.execute(
            "SELECT id FROM categories WHERE user_id = 'usr_owner' AND name = 'Shopping'"
        ).fetchone()["id"]
        cat_home = conn.execute(
            "SELECT id FROM categories WHERE user_id = 'usr_owner' AND name = 'Home'"
        ).fetchone()["id"]

        conn.execute(
            """
            INSERT INTO institutions (
                id, user_id, provider_item_id, provider_institution_id, name,
                provider_type, status, created_at
            )
            VALUES ('inst_m', 'usr_owner', 'item_m', 'ins_m', 'Chase', 'plaid', 'connected', '2026-01-01T00:00:00Z')
            """
        )
        conn.execute(
            """
            INSERT INTO accounts (
                id, user_id, institution_id, provider_account_id, name, mask, type, subtype, current_balance
            )
            VALUES ('acc_m', 'usr_owner', 'inst_m', 'pa_m', 'Sapphire', '5555', 'credit', 'credit card', 500.0)
            """
        )

        # 3 expenses from Costco (with mixed case/spaces & both <100 and ==100 confidence),
        # 1 from another merchant, 1 transfer from Costco (must be untouched), and 1 income (must be untouched).
        tx_rows = [
            ("tx_c1", "2026-12-01", "Costco Wholesale", 120.00, cat_shop, 48, 0, 0),
            ("tx_c2", "2026-12-05", "costco   wholesale", 95.50, cat_home, 100, 0, 0),
            ("tx_c3", "2026-12-09", "Costco Wholesale", 64.25, cat_shop, 60, 0, 0),
            ("tx_other_m", "2026-12-06", "Target", 45.00, cat_shop, 50, 0, 0),
            ("tx_c_tr", "2026-12-07", "Costco Wholesale", 80.00, cat_shop, 90, 1, 0),
            ("tx_c_inc", "2026-12-08", "Costco Wholesale", -50.00, cat_shop, 90, 0, 1),
        ]
        for tid, dt, merch, amt, cid, conf, is_tr, is_inc in tx_rows:
            conn.execute(
                """
                INSERT INTO transactions (
                    id, user_id, account_id, provider_tx_id, date, posted_date,
                    merchant_name, raw_description, amount, payment_channel,
                    category_id, category_confidence, is_pending, is_transfer, is_income
                )
                VALUES (?, 'usr_owner', 'acc_m', ?, ?, ?, ?, ?, ?, 'card', ?, ?, 0, ?, ?)
                """,
                (tid, f"p_{tid}", dt, dt, merch, merch.upper(), amt, cid, conf, is_tr, is_inc),
            )

    # 1. Check same-merchant count endpoint -> exactly 2 other non-transfer, non-income Costco expenses
    cnt_res = client.get("/api/transactions/tx_c1/same-merchant-count")
    assert cnt_res.status_code == 200
    assert cnt_res.json() == {
        "merchant_name": "Costco Wholesale",
        "other_expense_count": 2,
        "other_unconfirmed_or_different_count": 2,
    }

    # 2. Without checkbox (default False) -> ONLY tx_c1 changes
    single_res = client.patch("/api/transactions/tx_c1", json={"category_id": cat_home})
    assert single_res.status_code == 200
    assert single_res.json()["category_id"] == cat_home
    assert single_res.json()["updated_same_merchant_count"] == 0
    by_id_mid = {
        t["id"]: t for t in client.get("/api/transactions?tx_type=all&include_transfers=true&limit=100").json()["items"]
    }
    assert by_id_mid["tx_c3"]["category_id"] == cat_shop

    # 3. With apply_category_to_same_merchant=True -> ALL 3 Costco expenses update to Groceries @ 100%,
    #    including previously-100%-confidence tx_c2! Target, transfer, and income rows remain untouched.
    bulk_res = client.patch(
        "/api/transactions/tx_c1",
        json={"category_id": cat_groc, "apply_category_to_same_merchant": True},
    )
    assert bulk_res.status_code == 200
    assert bulk_res.json()["category_id"] == cat_groc
    assert bulk_res.json()["updated_same_merchant_count"] == 2

    by_id = {
        t["id"]: t for t in client.get("/api/transactions?tx_type=all&include_transfers=true&limit=100").json()["items"]
    }
    for cid_tx in ("tx_c1", "tx_c2", "tx_c3"):
        assert by_id[cid_tx]["category_id"] == cat_groc
        assert by_id[cid_tx]["category_confidence"] == 100
    assert by_id["tx_other_m"]["category_id"] == cat_shop
    assert by_id["tx_c_tr"]["category_id"] == cat_shop
    assert by_id["tx_c_inc"]["category_id"] == cat_shop

    # 4. Merchant rule saved so future synced Costco transactions arrive in Groceries @ 100%
    with get_db() as conn:
        rule = conn.execute(
            "SELECT category_id FROM merchant_rules WHERE user_id = 'usr_owner' AND merchant_key = 'costco wholesale'"
        ).fetchone()
    assert rule is not None
    assert rule["category_id"] == cat_groc


def test_transactions_sorting_by_date_and_amount(client: TestClient):
    """Verify GET /api/transactions sorting by date and amount (asc/desc) across expenses, income, and pagination."""
    with get_db() as conn:
        cat_other = conn.execute(
            "SELECT id FROM categories WHERE user_id = 'usr_owner' AND is_default_other = 1"
        ).fetchone()["id"]
        conn.execute(
            """
            INSERT INTO institutions (
                id, user_id, provider_item_id, provider_institution_id, name,
                provider_type, status, created_at
            )
            VALUES ('inst_s', 'usr_owner', 'item_s', 'ins_s', 'Chase', 'plaid', 'connected', '2026-01-01T00:00:00Z')
            """
        )
        conn.execute(
            """
            INSERT INTO accounts (
                id, user_id, institution_id, provider_account_id, name, mask, type, subtype, current_balance
            )
            VALUES
                ('acc_s_cc', 'usr_owner', 'inst_s', 'pa_scc', 'Sapphire', '1234', 'credit', 'credit card', 500.0),
                ('acc_s_chk', 'usr_owner', 'inst_s', 'pa_schk', 'Checking', '5678', 'depository', 'checking', 4000.0)
            """
        )

        rows = [
            ("tx_e1", "acc_s_cc", "2026-12-01", "Small Coffee", 8.50, 0, ""),
            ("tx_e2", "acc_s_cc", "2026-12-10", "Big Flight", 620.00, 0, ""),
            ("tx_e3", "acc_s_cc", "2026-12-05", "Mid Dinner", 85.00, 0, ""),
            ("tx_e4", "acc_s_cc", "2026-12-08", "Partial Credit", -25.00, 0, ""),
            ("tx_i1", "acc_s_chk", "2026-12-02", "Savings Interest", -42.00, 1, "interest"),
            ("tx_i2", "acc_s_chk", "2026-12-15", "Payroll", -3500.00, 1, "salary"),
            ("tx_i3", "acc_s_chk", "2026-12-07", "Bonus", -900.00, 1, "bonus"),
        ]
        for tid, acc, dt, merch, amt, is_inc, src in rows:
            conn.execute(
                """
                INSERT INTO transactions (
                    id, user_id, account_id, provider_tx_id, date, posted_date,
                    merchant_name, raw_description, amount, payment_channel,
                    category_id, category_confidence, is_pending, is_transfer,
                    is_income, income_source, income_locked
                )
                VALUES (?, 'usr_owner', ?, ?, ?, ?, ?, ?, ?, 'card', ?, 100, 0, 0, ?, ?, 1)
                """,
                (tid, acc, f"p_{tid}", dt, dt, merch, merch.upper(), amt, cat_other, is_inc, src),
            )

    # Expenses by date desc / asc
    date_desc = [t["id"] for t in client.get("/api/transactions?sort_by=date&sort_dir=desc").json()["items"]]
    assert date_desc == ["tx_e2", "tx_e4", "tx_e3", "tx_e1"]
    date_asc = [t["id"] for t in client.get("/api/transactions?sort_by=date&sort_dir=asc").json()["items"]]
    assert date_asc == ["tx_e1", "tx_e3", "tx_e4", "tx_e2"]

    # Expenses by amount desc (highest spend first) / asc (lowest / credits first)
    amt_desc = [t["id"] for t in client.get("/api/transactions?sort_by=amount&sort_dir=desc").json()["items"]]
    assert amt_desc == ["tx_e2", "tx_e3", "tx_e1", "tx_e4"]
    amt_asc = [t["id"] for t in client.get("/api/transactions?sort_by=amount&sort_dir=asc").json()["items"]]
    assert amt_asc == ["tx_e4", "tx_e1", "tx_e3", "tx_e2"]

    # Pagination respects amount sort cleanly across pages
    p1 = client.get("/api/transactions?sort_by=amount&sort_dir=desc&limit=2&offset=0").json()
    p2 = client.get("/api/transactions?sort_by=amount&sort_dir=desc&limit=2&offset=2").json()
    assert [t["id"] for t in p1["items"]] + [t["id"] for t in p2["items"]] == amt_desc

    # Income by amount desc (highest earned income +$3500 first) / asc (lowest +$42 first)
    inc_desc = [
        t["id"]
        for t in client.get("/api/transactions?tx_type=income&sort_by=amount&sort_dir=desc").json()["items"]
    ]
    assert inc_desc == ["tx_i2", "tx_i3", "tx_i1"]
    inc_asc = [
        t["id"]
        for t in client.get("/api/transactions?tx_type=income&sort_by=amount&sort_dir=asc").json()["items"]
    ]
    assert inc_asc == ["tx_i1", "tx_i3", "tx_i2"]


def test_manual_category_change_sets_100_confidence_and_survives_pending_post(client: TestClient):
    """Manually changing an expense's category sets 100% confidence, removes it from Swipe,
    and carries over cleanly if a pending transaction later posts via pending_transaction_id."""
    from app.database import get_db
    from app.providers.base import ProviderSyncBatch, ProviderTransaction
    from app.services.sync_service import _apply_sync_batch

    cats = {c["name"]: c["id"] for c in client.get("/api/categories").json()}
    cat_other = cats["Other"]
    cat_travel = cats["Travel"]

    with get_db() as conn:
        conn.execute(
            """
            INSERT INTO institutions (
                id, user_id, provider_item_id, provider_institution_id, name,
                provider_type, status, created_at
            )
            VALUES ('inst_pend', 'usr_owner', 'item_pend', 'prov_pend', 'Amex', 'plaid', 'connected', '2026-01-01T00:00:00Z')
            """
        )
        conn.execute(
            """
            INSERT INTO accounts (id, user_id, institution_id, provider_account_id, name, mask, type, subtype, current_balance)
            VALUES ('acc_pend', 'usr_owner', 'inst_pend', 'pacc_pend', 'Platinum', '1009', 'credit', 'credit card', 200.0)
            """
        )
        conn.execute(
            """
            INSERT INTO transactions (
                id, user_id, account_id, provider_tx_id, date, posted_date,
                merchant_name, raw_description, amount, payment_channel,
                category_id, category_confidence, rejected_category_ids, is_pending, is_transfer
            )
            VALUES (
                'tx_pend_1', 'usr_owner', 'acc_pend', 'plaid_pend_abc', '2026-12-16', NULL,
                'CLEAR ME', 'CLEAR ME ANNUAL', 209.00, 'card',
                ?, 42, '["cat_groceries"]', 1, 0
            )
            """,
            (cat_other,),
        )

    # Before manual edit: present in Swipe review queue at 42% confidence
    queue_before = client.get("/api/transactions/review-queue").json()
    assert queue_before["total_unverified"] == 1

    # Manually change category (without same-merchant bulk flag)
    patch_res = client.patch(
        "/api/transactions/tx_pend_1",
        json={"category_id": cat_travel, "user_note": "Airport expedited security"},
    )
    assert patch_res.status_code == 200
    updated = patch_res.json()
    assert updated["category_id"] == cat_travel
    assert updated["category_confidence"] == 100
    assert updated["rejected_category_ids"] == []

    # Immediately removed from Swipe review queue and last_reviewed_at recorded
    queue_after = client.get("/api/transactions/review-queue").json()
    assert queue_after["total_unverified"] == 0
    with get_db() as conn:
        reviewed_at = conn.execute(
            "SELECT last_reviewed_at FROM transactions WHERE id = 'tx_pend_1'"
        ).fetchone()["last_reviewed_at"]
        assert reviewed_at is not None

        # Simulate Plaid posting the pending transaction with a new provider_tx_id
        batch = ProviderSyncBatch(
            added=[
                ProviderTransaction(
                    provider_tx_id="plaid_posted_xyz",
                    provider_account_id="pacc_pend",
                    date="2026-12-16",
                    posted_date="2026-12-17",
                    merchant_name="CLEAR ME",
                    raw_description="CLEAR ME ANNUAL MEMBERSHIP",
                    amount=209.00,
                    payment_channel="card",
                    suggested_category="Other",
                    initial_confidence=38,
                    is_pending=False,
                    is_transfer=False,
                    pending_transaction_id="plaid_pend_abc",
                )
            ],
            removed_ids=["plaid_pend_abc"],
        )
        _apply_sync_batch(
            conn,
            user_id="usr_owner",
            institution_id="inst_pend",
            institution_name="Amex",
            acc_map={"pacc_pend": "acc_pend"},
            batch=batch,
        )

    # Posted transaction preserved manual Travel category, 100% confidence, and note!
    txs = client.get("/api/transactions").json()["items"]
    assert len(txs) == 1
    posted = txs[0]
    assert posted["is_pending"] is False
    assert posted["category_id"] == cat_travel
    assert posted["category_confidence"] == 100
    assert posted["user_note"] == "Airport expedited security"
    assert client.get("/api/transactions/review-queue").json()["total_unverified"] == 0


def test_quick_confirm_same_merchant_count_and_choices(client: TestClient):
    """Quick-confirm inspects same-merchant actionable siblings (unconfirmed or different category)
    and supports confirming either only the tapped expense or all same-merchant expenses."""
    from app.database import get_db

    cats = {c["name"]: c["id"] for c in client.get("/api/categories").json()}
    cat_rest = cats["Restaurants"]
    cat_other = cats["Other"]

    with get_db() as conn:
        conn.execute(
            """
            INSERT INTO institutions (
                id, user_id, provider_item_id, provider_institution_id, name,
                provider_type, status, created_at
            )
            VALUES ('inst_qc', 'usr_owner', 'item_qc', 'prov_qc', 'Chase', 'plaid', 'connected', '2026-01-01T00:00:00Z')
            """
        )
        conn.execute(
            """
            INSERT INTO accounts (id, user_id, institution_id, provider_account_id, name, mask, type, subtype, current_balance)
            VALUES ('acc_qc', 'usr_owner', 'inst_qc', 'pacc_qc', 'Sapphire', '4321', 'credit', 'credit card', 100.0)
            """
        )
        # 4 Philz Coffee rows:
        # tx_qc_1: Restaurants @ 60% (the one user taps Confirm on)
        # tx_qc_2: Restaurants @ 60% (unconfirmed same category -> actionable)
        # tx_qc_3: Other @ 100% (different category -> actionable)
        # tx_qc_4: Restaurants @ 100% (already confirmed same category -> NOT actionable)
        # tx_qc_solo: Solo Cafe @ 55% (no other same-merchant rows)
        rows = [
            ("tx_qc_1", "Philz Coffee", cat_rest, 60),
            ("tx_qc_2", "PHILZ   COFFEE", cat_rest, 60),
            ("tx_qc_3", "Philz Coffee", cat_other, 100),
            ("tx_qc_4", "Philz Coffee", cat_rest, 100),
            ("tx_qc_solo", "Solo Cafe", cat_rest, 55),
        ]
        for idx, (tid, merch, cid, conf) in enumerate(rows, start=1):
            conn.execute(
                """
                INSERT INTO transactions (
                    id, user_id, account_id, provider_tx_id, date, posted_date,
                    merchant_name, raw_description, amount, payment_channel,
                    category_id, category_confidence, is_pending, is_transfer
                )
                VALUES (?, 'usr_owner', 'acc_qc', ?, ?, ?, ?, ?, 6.50, 'card', ?, ?, 0, 0)
                """,
                (tid, f"p_{tid}", f"2026-12-0{idx}", f"2026-12-0{idx}", merch, merch.upper(), cid, conf),
            )

    # Solo merchant has 0 other expenses -> immediate one-tap confirm
    solo_info = client.get("/api/transactions/tx_qc_solo/same-merchant-count").json()
    assert solo_info["other_expense_count"] == 0
    assert solo_info["other_unconfirmed_or_different_count"] == 0

    # Philz Coffee has 3 other expenses, 2 of which are actionable (tx_qc_2 unconfirmed + tx_qc_3 different category)
    philz_info = client.get("/api/transactions/tx_qc_1/same-merchant-count").json()
    assert philz_info["other_expense_count"] == 3
    assert philz_info["other_unconfirmed_or_different_count"] == 2

    # Choice 1: "Only this expense" -> updates tx_qc_1 to 100%, leaves tx_qc_2 (60%) and tx_qc_3 (Other) untouched
    res_one = client.patch(
        "/api/transactions/tx_qc_1",
        json={"category_id": cat_rest, "apply_category_to_same_merchant": False},
    )
    assert res_one.status_code == 200
    assert res_one.json()["category_confidence"] == 100
    assert res_one.json()["updated_same_merchant_count"] == 0

    by_id = {t["id"]: t for t in client.get("/api/transactions").json()["items"]}
    assert by_id["tx_qc_1"]["category_confidence"] == 100
    assert by_id["tx_qc_2"]["category_confidence"] == 60
    assert by_id["tx_qc_3"]["category_id"] == cat_other

    # Choice 2: Confirm tx_qc_2 with "Yes, all same merchant" -> brings ALL Philz Coffee rows to Restaurants @ 100%
    res_all = client.patch(
        "/api/transactions/tx_qc_2",
        json={"category_id": cat_rest, "apply_category_to_same_merchant": True},
    )
    assert res_all.status_code == 200
    assert res_all.json()["category_confidence"] == 100
    assert res_all.json()["updated_same_merchant_count"] == 3

    by_id_after = {t["id"]: t for t in client.get("/api/transactions").json()["items"]}
    for tid in ("tx_qc_1", "tx_qc_2", "tx_qc_3", "tx_qc_4"):
        assert by_id_after[tid]["category_id"] == cat_rest
        assert by_id_after[tid]["category_confidence"] == 100

    # Now actionable count for any Philz row is 0!
    philz_after = client.get("/api/transactions/tx_qc_1/same-merchant-count").json()
    assert philz_after["other_expense_count"] == 3
    assert philz_after["other_unconfirmed_or_different_count"] == 0


def test_credit_card_perks_hybrid_tracking_and_roi(client: TestClient):
    """Verify preset templates (Amex Platinum, CSP, Bilt), hybrid auto-matching including
    paired same_card_offset credits, December Uber Cash bonus, anniversary windows,
    manual Mark Used / partial / Undo overrides, expiring-soon alerts, and Annual Fee ROI."""
    from app.database import get_db

    # 1. Templates include Amex Platinum, Chase Sapphire Preferred, Bilt tiers, and Custom
    tpl_res = client.get("/api/perks/templates")
    assert tpl_res.status_code == 200
    tpl_ids = {t["template_id"] for t in tpl_res.json()}
    assert {"amex_platinum", "chase_sapphire_preferred", "bilt_obsidian", "bilt_palladium", "bilt_blue", "custom"}.issubset(tpl_ids)

    cats = {c["name"]: c["id"] for c in client.get("/api/categories").json()}
    cat_other = cats["Other"]

    with get_db() as conn:
        conn.execute(
            """
            INSERT INTO institutions (
                id, user_id, provider_item_id, provider_institution_id, name,
                provider_type, status, created_at
            )
            VALUES
                ('inst_amex', 'usr_owner', 'item_amex', 'ins_amex', 'American Express', 'plaid', 'connected', '2026-01-01T00:00:00Z'),
                ('inst_chase', 'usr_owner', 'item_chase', 'ins_chase', 'Chase', 'plaid', 'connected', '2026-01-01T00:00:00Z')
            """
        )
        conn.execute(
            """
            INSERT INTO accounts (
                id, user_id, institution_id, provider_account_id, name, mask, type, subtype, current_balance
            )
            VALUES
                ('acc_amex_plat', 'usr_owner', 'inst_amex', 'pa_plat', 'Platinum Card', '1008', 'credit', 'credit card', 1200.0),
                ('acc_csp', 'usr_owner', 'inst_chase', 'pa_csp', 'Sapphire Preferred', '4412', 'credit', 'credit card', 350.0)
            """
        )
        # Seed Amex Platinum transactions:
        # - Paired same_card_offset CLEAR charge (+209) + credit (-209) -> credit MUST count as $209 redeemed!
        # - Normal statement credits: Digital Entertainment (-25 in Nov and -25 in Dec), partial Resy credit (-45 in Q4),
        #   and an Amex Autopay cross_account payment (-1200) that MUST be ignored even if text mentions something generic.
        # Seed CSP transaction:
        # - Chase Travel hotel credit (-100) on 2026-05-10 (within anniversary year Mar 15, 2026 - Mar 14, 2027)
        tx_rows = [
            ("tx_pk_clr_chg", "acc_amex_plat", "2026-12-10", "CLEAR ME", "CLEAR ME ANNUAL", 209.00, 1, "same_card_offset", "tx_pk_clr_crd"),
            ("tx_pk_clr_crd", "acc_amex_plat", "2026-12-12", "AMEX CLEAR CREDIT", "AMEX CLEAR+ STATEMENT CREDIT", -209.00, 1, "same_card_offset", "tx_pk_clr_chg"),
            ("tx_pk_dig_nov", "acc_amex_plat", "2026-11-18", "AMEX DIGITAL ENTERTAINMENT", "NYTIMES DIGITAL CREDIT", -25.00, 0, "", None),
            ("tx_pk_dig_dec", "acc_amex_plat", "2026-12-14", "AMEX DIGITAL ENTERTAINMENT", "DISNEY+ DIGITAL CREDIT", -25.00, 0, "", None),
            ("tx_pk_resy_q4", "acc_amex_plat", "2026-11-22", "AMEX RESY CREDIT", "RESY DINING STATEMENT CREDIT", -45.00, 0, "", None),
            ("tx_pk_autopay", "acc_amex_plat", "2026-12-05", "AMEX AUTOPAY", "AUTOPAY PAYMENT THANK YOU CLEAR", -1200.00, 1, "cross_account", None),
            ("tx_pk_csp_htl", "acc_csp", "2026-05-10", "CHASE TRAVEL HOTEL CREDIT", "ANNUAL HOTEL CREDIT CHASE TRAVEL", -100.00, 0, "", None),
        ]
        for tid, acc, dt, merch, raw, amt, is_tr, mtype, pair_id in tx_rows:
            conn.execute(
                """
                INSERT INTO transactions (
                    id, user_id, account_id, provider_tx_id, date, posted_date,
                    merchant_name, raw_description, amount, payment_channel,
                    category_id, category_confidence, is_pending, is_transfer,
                    transfer_match_type, transfer_pair_id
                )
                VALUES (?, 'usr_owner', ?, ?, ?, ?, ?, ?, ?, 'card', ?, 100, 0, ?, ?, ?)
                """,
                (tid, acc, f"p_{tid}", dt, dt, merch, raw, amt, cat_other, is_tr, mtype, pair_id),
            )

    # 2. Enroll Amex Platinum linked to acc_amex_plat and CSP linked to acc_csp (renewal Mar 15)
    r1 = client.post(
        "/api/perks/cards?as_of=2026-12-18",
        json={"template_id": "amex_platinum", "account_id": "acc_amex_plat"},
    )
    assert r1.status_code == 201
    r2 = client.post(
        "/api/perks/cards?as_of=2026-12-18",
        json={
            "template_id": "chase_sapphire_preferred",
            "account_id": "acc_csp",
            "renewal_month": 3,
            "renewal_day": 15,
        },
    )
    assert r2.status_code == 201
    dash = r2.json()

    assert dash["total_annual_fees"] == 990.0  # 895 + 95
    cards_by_tpl = {c["template_id"]: c for c in dash["cards"]}
    plat = cards_by_tpl["amex_platinum"]
    csp = cards_by_tpl["chase_sapphire_preferred"]

    plat_perks = {p["name"]: p for p in plat["perks"]}
    csp_perks = {p["name"]: p for p in csp["perks"]}

    # CLEAR+ auto-matched the paired same_card_offset credit (-$209 of $219 allowance -> partial)
    clear_p = plat_perks["CLEAR+ Membership Credit"]
    assert clear_p["auto_matched_amount"] == 209.0
    assert clear_p["used_amount"] == 209.0
    assert clear_p["remaining_amount"] == 10.0
    assert clear_p["status"] == "partial"
    assert clear_p["usage_source"] == "auto"
    assert len(clear_p["matched_transactions"]) == 1
    assert clear_p["matched_transactions"][0]["is_paired_offset"] is True

    # Digital Entertainment matched BOTH Nov ($25) and Dec ($25) -> current cycle $25 used, YTD $50!
    dig_p = plat_perks["Digital Entertainment Credit"]
    assert dig_p["used_amount"] == 25.0
    assert dig_p["status"] == "used"
    assert dig_p["ytd_redeemed"] == 50.0

    # Resy Q4 partial credit ($45 of $100) + expiring soon (13 days left until Dec 31!)
    resy_p = plat_perks["Resy Dining Credit"]
    assert resy_p["used_amount"] == 45.0
    assert resy_p["remaining_amount"] == 55.0
    assert resy_p["status"] == "partial"
    assert resy_p["is_expiring_soon"] is True
    assert resy_p["days_remaining"] == 13

    # Uber Cash December bonus ($15 + $20 bonus = $35 in December!)
    uber_p = plat_perks["Uber Cash"]
    assert uber_p["allowance"] == 35.0
    assert uber_p["period_key"] == "2026-12"
    assert uber_p["used_amount"] == 0.0
    assert uber_p["is_expiring_soon"] is True

    # Verify November check gives $15 allowance (no Dec bonus)
    nov_dash = client.get("/api/perks?as_of=2026-11-10").json()
    nov_plat = next(c for c in nov_dash["cards"] if c["template_id"] == "amex_platinum")
    nov_uber = next(p for p in nov_plat["perks"] if p["name"] == "Uber Cash")
    assert nov_uber["allowance"] == 15.0

    # CSP Anniversary Hotel Credit auto-matched $100 within Mar 15 2026 - Mar 14 2027
    csp_hotel = csp_perks["Chase Travel Hotel Credit"]
    assert csp_hotel["period_key"] == "anniv:2026-03-15"
    assert csp_hotel["used_amount"] == 100.0
    assert csp_hotel["status"] == "used"
    assert csp["ytd_redeemed"] == 100.0
    assert csp["net_value"] == 5.0  # $100 redeemed - $95 fee

    # 3. 1-tap Manual Mark Used on Uber Cash ($35), then partial amount ($18), then Undo (clear_override)
    mark_res = client.put(
        f"/api/perks/items/{uber_p['id']}/usage?as_of=2026-12-18",
        json={"is_marked_used": True, "note": "Used on Uber Eats"},
    )
    assert mark_res.status_code == 200
    plat_after_mark = next(c for c in mark_res.json()["cards"] if c["template_id"] == "amex_platinum")
    uber_after_mark = next(p for p in plat_after_mark["perks"] if p["id"] == uber_p["id"])
    assert uber_after_mark["used_amount"] == 35.0
    assert uber_after_mark["status"] == "used"
    assert uber_after_mark["usage_source"] == "manual"
    assert uber_after_mark["is_expiring_soon"] is False
    assert uber_after_mark["manual_note"] == "Used on Uber Eats"
    # Amex Platinum YTD = 209 (CLEAR) + 50 (Digital) + 45 (Resy) + 35 (Uber) = 339.0
    assert plat_after_mark["ytd_redeemed"] == 339.0
    assert plat_after_mark["net_value"] == round(339.0 - 895.0, 2)

    # Partial manual amount
    part_res = client.put(
        f"/api/perks/items/{uber_p['id']}/usage?as_of=2026-12-18",
        json={"manual_amount": 18.0},
    )
    assert part_res.status_code == 200
    uber_part = next(
        p for c in part_res.json()["cards"] for p in c["perks"] if p["id"] == uber_p["id"]
    )
    assert uber_part["used_amount"] == 18.0
    assert uber_part["remaining_amount"] == 17.0
    assert uber_part["status"] == "partial"

    # Clear override -> back to 0 available
    clr_res = client.put(
        f"/api/perks/items/{uber_p['id']}/usage?as_of=2026-12-18",
        json={"clear_override": True},
    )
    assert clr_res.status_code == 200
    uber_clr = next(
        p for c in clr_res.json()["cards"] for p in c["perks"] if p["id"] == uber_p["id"]
    )
    assert uber_clr["used_amount"] == 0.0
    assert uber_clr["usage_source"] == "none"

    # 4. Custom perk creation, card fee update, perk disable & delete
    add_p = client.post(
        f"/api/perks/cards/{csp['id']}/perks?as_of=2026-12-18",
        json={
            "name": "Custom Dining Bonus",
            "amount": 50.0,
            "cadence": "annual_calendar",
            "tracking_mode": "manual",
        },
    )
    assert add_p.status_code == 201
    custom_p = next(
        p for c in add_p.json()["cards"] if c["id"] == csp["id"] for p in c["perks"] if p["name"] == "Custom Dining Bonus"
    )

    upd_card = client.patch(
        f"/api/perks/cards/{plat['id']}?as_of=2026-12-18",
        json={"annual_fee": 695.0},
    )
    assert upd_card.status_code == 200
    assert next(c for c in upd_card.json()["cards"] if c["id"] == plat["id"])["annual_fee"] == 695.0

    del_p = client.delete(f"/api/perks/items/{custom_p['id']}?as_of=2026-12-18")
    assert del_p.status_code == 200
    assert all(p["id"] != custom_p["id"] for c in del_p.json()["cards"] for p in c["perks"])


def test_csr_preset_and_whole_cycle_perks_breakdown(client: TestClient):
    """Verify Chase Sapphire Reserve ($795) preset, Bilt Obsidian 2027 transition perk,
    whole-cycle period breakdowns (calendar vs billable year), and past-period logging."""
    tpls = client.get("/api/perks/templates").json()
    tpl_ids = [t["template_id"] for t in tpls]
    assert tpl_ids[:3] == ["amex_platinum", "chase_sapphire_reserve", "bilt_obsidian"]

    # Enroll CSR (renewal June 1) and Bilt Obsidian (renewal Sep 1)
    r_csr = client.post(
        "/api/perks/cards?as_of=2026-08-15",
        json={"template_id": "chase_sapphire_reserve", "renewal_month": 6, "renewal_day": 1},
    )
    assert r_csr.status_code == 201
    r_bilt = client.post(
        "/api/perks/cards?as_of=2026-08-15",
        json={"template_id": "bilt_obsidian", "renewal_month": 9, "renewal_day": 1},
    )
    assert r_bilt.status_code == 201
    dash = r_bilt.json()

    cards = {c["template_id"]: c for c in dash["cards"]}
    csr = cards["chase_sapphire_reserve"]
    bilt = cards["bilt_obsidian"]

    assert csr["annual_fee"] == 795.0
    assert csr["cycle_summary"] == "Mixed: Billable + Calendar Yr"

    csr_perks = {p["name"]: p for p in csr["perks"]}
    travel = csr_perks["Annual Travel Credit"]
    assert travel["cycle_type"] == "anniversary"
    assert travel["cycle_total"] == 300.0
    assert len(travel["cycle_periods"]) == 1
    assert travel["cycle_periods"][0]["period_key"] == "anniv:2026-06-01"

    dining = csr_perks["Exclusive Tables Dining Credit"]
    assert dining["cycle_type"] == "calendar"
    assert dining["cycle_total"] == 300.0
    assert [seg["short_label"] for seg in dining["cycle_periods"]] == ["H1", "H2"]
    assert dining["cycle_periods"][0]["status"] == "missed"
    assert dining["cycle_periods"][1]["is_current"] is True

    dd = csr_perks["DoorDash Monthly Promos"]
    assert len(dd["cycle_periods"]) == 12
    assert dd["cycle_periods"][7]["is_current"] is True  # August
    assert dd["cycle_periods"][8]["is_future"] is True   # September

    # Log usage for past H1 period via period_key -> updates whole-cycle total without touching H2
    log_h1 = client.put(
        f"/api/perks/items/{dining['id']}/usage?as_of=2026-08-15",
        json={"period_key": "2026-H1", "is_marked_used": True, "note": "Used in May"},
    )
    assert log_h1.status_code == 200
    csr_after = next(c for c in log_h1.json()["cards"] if c["template_id"] == "chase_sapphire_reserve")
    dining_after = next(p for p in csr_after["perks"] if p["id"] == dining["id"])
    assert dining_after["cycle_used"] == 150.0
    assert dining_after["cycle_percent"] == 50.0
    assert dining_after["used_amount"] == 0.0  # H2 current window still open
    assert dining_after["cycle_periods"][0]["status"] == "used"

    # Bilt Obsidian ships 2027 Anniversary Bilt Cash disabled by default so potential isn't double-counted
    bilt_perks = {p["name"]: p for p in bilt["perks"]}
    assert bilt_perks["Bilt Travel Hotel Credit"]["is_active"] is True
    assert bilt_perks["Annual Bilt Cash Credit (2027+)"]["is_active"] is False
    assert bilt["cycle_summary"] == "Calendar Year (Jan–Dec)"


def test_swipe_preferences_date_range_sort_account_pending_and_skip(client: TestClient):
    link_res = client.post(
        "/api/accounts/link",
        json={
            "provider_institution_id": "mock_atlas_bank",
            "selected_account_ids": ["mock_acc_atlas_checking", "mock_acc_atlas_card"],
        },
    )
    assert link_res.status_code == 201

    # 1. Review preferences default cleanly and persist updates + validate dates
    pref_get = client.get("/api/transactions/review-preferences")
    assert pref_get.status_code == 200
    assert pref_get.json() == {
        "swipe_date_preset": "all",
        "swipe_start_date": None,
        "swipe_end_date": None,
        "swipe_max_confidence": 99,
        "swipe_sort_by": "confidence",
        "swipe_hide_pending": False,
    }

    bad_pref = client.put(
        "/api/transactions/review-preferences",
        json={"swipe_date_preset": "custom", "swipe_start_date": "not-a-date"},
    )
    assert bad_pref.status_code == 400

    pref_put = client.put(
        "/api/transactions/review-preferences",
        json={
            "swipe_date_preset": "custom",
            "swipe_start_date": "2026-01-15",
            "swipe_end_date": "2026-12-31",
            "swipe_max_confidence": 59,
            "swipe_sort_by": "date_desc",
            "swipe_hide_pending": True,
        },
    )
    assert pref_put.status_code == 200
    assert pref_put.json()["swipe_start_date"] == "2026-01-15"
    assert pref_put.json()["swipe_sort_by"] == "date_desc"
    assert pref_put.json()["swipe_hide_pending"] is True

    # Reload confirms persistence
    assert client.get("/api/transactions/review-preferences").json() == pref_put.json()

    # 2. Fetch full unfiltered queue to determine concrete date cutoff & accounts
    full_queue = client.get("/api/transactions/review-queue?limit=100").json()
    all_items = full_queue["items"]
    assert len(all_items) >= 8
    assert full_queue["badge_unverified"] == full_queue["total_unverified"]

    # Sort newest first and pick a mid-point start_date that excludes older items
    by_date_res = client.get("/api/transactions/review-queue?limit=100&sort_by=date_desc")
    assert by_date_res.status_code == 200
    by_date_items = by_date_res.json()["items"]
    dates = [c["transaction"]["date"] for c in by_date_items]
    assert dates == sorted(dates, reverse=True)

    # Sort largest amount first
    by_amt_res = client.get("/api/transactions/review-queue?limit=100&sort_by=amount_desc")
    assert by_amt_res.status_code == 200
    amounts = [abs(c["transaction"]["amount"]) for c in by_amt_res.json()["items"]]
    assert amounts == sorted(amounts, reverse=True)

    # Date range filter scopes both items and badge_unverified
    unique_dates = sorted(set(dates))
    assert len(unique_dates) >= 3
    cutoff = unique_dates[len(unique_dates) // 2]
    ranged = client.get(f"/api/transactions/review-queue?limit=100&start_date={cutoff}").json()
    assert ranged["total_unverified"] < full_queue["total_unverified"]
    assert ranged["badge_unverified"] == ranged["total_unverified"]
    assert all(c["transaction"]["date"] >= cutoff for c in ranged["items"])

    # Account filter scopes total_unverified without changing date-scoped badge_unverified
    first_acc_id = ranged["items"][0]["transaction"]["account_id"]
    acc_filtered = client.get(
        f"/api/transactions/review-queue?limit=100&start_date={cutoff}&account_id={first_acc_id}"
    ).json()
    assert all(c["transaction"]["account_id"] == first_acc_id for c in acc_filtered["items"])
    assert acc_filtered["badge_unverified"] == ranged["badge_unverified"]

    # Hide pending filter excludes pending rows
    existing_pending = sum(1 for c in ranged["items"] if c["transaction"]["is_pending"])
    non_pending_target = next(c for c in ranged["items"] if not c["transaction"]["is_pending"])
    with get_db() as conn:
        conn.execute(
            "UPDATE transactions SET is_pending = 1 WHERE id = ?",
            (non_pending_target["transaction"]["id"],),
        )

    no_pending = client.get(
        f"/api/transactions/review-queue?limit=100&start_date={cutoff}&hide_pending=true"
    ).json()
    assert all(not c["transaction"]["is_pending"] for c in no_pending["items"])
    assert no_pending["total_unverified"] == ranged["total_unverified"] - (existing_pending + 1)
    assert no_pending["badge_unverified"] == no_pending["total_unverified"]

    # Skip (exclude_ids) excludes skipped cards and reports skipped_in_filter
    skip_id = no_pending["items"][0]["transaction"]["id"]
    after_skip = client.get(
        f"/api/transactions/review-queue?limit=100&start_date={cutoff}&hide_pending=true&exclude_ids={skip_id}"
    ).json()
    assert all(c["transaction"]["id"] != skip_id for c in after_skip["items"])
    assert after_skip["skipped_in_filter"] == 1
    assert after_skip["total_unverified"] == no_pending["total_unverified"] - 1
    assert after_skip["badge_unverified"] == no_pending["badge_unverified"]

    # Swipe Down under low-confidence + start_date keeps remaining_unverified scoped and lists rejected_categories
    low_q = client.get(
        f"/api/transactions/review-queue?limit=100&max_confidence=59&start_date={cutoff}"
    ).json()
    if low_q["items"]:
        target_low = low_q["items"][0]
        down_res = client.post(
            f"/api/transactions/{target_low['transaction']['id']}/swipe",
            json={
                "direction": "down",
                "presented_alternative_id": target_low["next_plausible_category"]["id"],
                "max_confidence": 59,
                "start_date": cutoff,
            },
        )
        assert down_res.status_code == 200
        down_body = down_res.json()
        assert down_body["remaining_unverified"] == low_q["total_unverified"]
        assert down_body["badge_unverified"] == ranged["badge_unverified"]
        assert len(down_body["updated_card"]["rejected_categories"]) == 2

    # Recovering an older transaction outside start_date sets matches_active_filter=False
    oldest_card = by_date_items[-1]
    assert oldest_card["transaction"]["date"] < cutoff
    swipe_old = client.post(
        f"/api/transactions/{oldest_card['transaction']['id']}/swipe",
        json={
            "direction": "right",
            "apply_to_same_merchant": False,
            "start_date": cutoff,
        },
    )
    assert swipe_old.status_code == 200
    rec_old = client.post(f"/api/transactions/swipe/recover?start_date={cutoff}")
    assert rec_old.status_code == 200
    assert rec_old.json()["recovered_card"]["transaction"]["id"] == oldest_card["transaction"]["id"]
    assert rec_old.json()["matches_active_filter"] is False


def test_swipe_opt_out_same_merchant_multi_purpose_defaults_history_ranking_and_guard(
    client: TestClient,
):
    link_res = client.post(
        "/api/accounts/link",
        json={
            "provider_institution_id": "mock_atlas_bank",
            "selected_account_ids": ["mock_acc_atlas_checking", "mock_acc_atlas_card"],
        },
    )
    assert link_res.status_code == 201

    queue = client.get("/api/transactions/review-queue?limit=100").json()["items"]

    # Multi-purpose (Amazon/Target/Walmart/Costco) & P2P/check default to single-expense (False)
    for card in queue:
        m_low = card["transaction"]["merchant_name"].lower()
        ch = card["transaction"]["payment_channel"].lower()
        if ch in ("zelle", "venmo", "check") or any(
            tok in m_low for tok in ("amazon", "amzn", "target", "walmart", "costco", "sam's club")
        ):
            assert card["default_apply_same_merchant"] is False
        else:
            assert card["default_apply_same_merchant"] is True

    # Find a merchant with >= 2 unverified items and swipe with apply_to_same_merchant=False
    multi_card = next(c for c in queue if c["same_merchant_count"] >= 2)
    tx_id = multi_card["transaction"]["id"]
    merchant = multi_card["transaction"]["merchant_name"]
    total_before = multi_card["same_merchant_count"]

    single_swipe = client.post(
        f"/api/transactions/{tx_id}/swipe",
        json={
            "direction": "right",
            "apply_to_same_merchant": False,
        },
    )
    assert single_swipe.status_code == 200
    body = single_swipe.json()
    assert body["merchant_updated_count"] == 1
    assert body["affected_tx_ids"] == [tx_id]
    assert body["applied_to_same_merchant"] is False

    # Siblings remain unverified and no merchant_rules row was saved
    same_merchant_txs = [
        t
        for t in client.get("/api/transactions?limit=500").json()["items"]
        if t["merchant_name"].strip().lower() == merchant.strip().lower()
    ]
    confirmed = [t for t in same_merchant_txs if t["category_confidence"] == 100]
    unconfirmed = [t for t in same_merchant_txs if t["category_confidence"] < 100]
    assert len(confirmed) == 1
    assert len(unconfirmed) == total_before - 1

    with get_db() as conn:
        rule = conn.execute(
            "SELECT * FROM merchant_rules WHERE merchant_key = ?",
            (merchant.strip().lower(),),
        ).fetchone()
        assert rule is None

    # Recover restores just that 1 transaction cleanly
    rec = client.post("/api/transactions/swipe/recover")
    assert rec.status_code == 200
    assert rec.json()["restored_count"] == 1

    # History-weighted ranking surfaces a custom user category first for the same merchant
    custom_cat_res = client.post(
        "/api/categories",
        json={"name": "Pets & Vet", "color": "#EC4899"},
    )
    assert custom_cat_res.status_code == 201
    custom_cat_id = custom_cat_res.json()["id"]

    # Confirm one sibling of `merchant` manually into custom category (without creating a rule)
    sibling_id = unconfirmed[0]["id"]
    patch_res = client.patch(
        f"/api/transactions/{sibling_id}",
        json={"category_id": custom_cat_id, "apply_category_to_same_merchant": False},
    )
    assert patch_res.status_code == 200

    # Refresh queue -> for the remaining unverified tx of `merchant`, custom category is now next_plausible!
    refreshed_queue = client.get("/api/transactions/review-queue?limit=100").json()["items"]
    matching_card = next(c for c in refreshed_queue if c["transaction"]["id"] == tx_id)
    assert matching_card["next_plausible_category"]["id"] == custom_cat_id

    # Guard: swiping a transfer or income transaction returns HTTP 400
    with get_db() as conn:
        income_tx = conn.execute(
            "SELECT id FROM transactions WHERE is_income = 1 LIMIT 1"
        ).fetchone()
        if income_tx is None:
            conn.execute("UPDATE transactions SET is_income = 1 WHERE id = ?", (tx_id,))
            blocked_id = tx_id
        else:
            blocked_id = str(income_tx["id"])

    blocked_res = client.post(
        f"/api/transactions/{blocked_id}/swipe",
        json={"direction": "right"},
    )
    assert blocked_res.status_code == 400


def test_swipe_mark_as_income_and_recover(client: TestClient):
    link_res = client.post(
        "/api/accounts/link",
        json={
            "provider_institution_id": "mock_atlas_bank",
            "selected_account_ids": ["mock_acc_atlas_checking", "mock_acc_atlas_card"],
        },
    )
    assert link_res.status_code == 201

    queue = client.get("/api/transactions/review-queue?limit=100").json()
    # Pick a merchant with >= 2 unverified items so we also verify siblings are untouched.
    target_card = next(c for c in queue["items"] if c["same_merchant_count"] >= 2)
    tx_id = target_card["transaction"]["id"]
    orig_conf = target_card["transaction"]["category_confidence"]
    merchant = target_card["transaction"]["merchant_name"]
    total_before = queue["total_unverified"]

    # Mark as Income via swipe
    res = client.post(
        f"/api/transactions/{tx_id}/swipe",
        json={"direction": "income", "apply_to_same_merchant": True},
    )
    assert res.status_code == 200
    body = res.json()
    assert body["direction"] == "income"
    assert body["transaction"]["is_income"] is True
    assert body["transaction"]["income_locked"] is True
    assert body["transaction"]["income_source"] != ""
    assert body["assigned_category"]["id"].startswith("income:")
    assert body["confidence"] == 100
    assert body["merchant_updated_count"] == 1
    assert body["affected_tx_ids"] == [tx_id]
    assert body["applied_to_same_merchant"] is False
    assert body["remaining_unverified"] == total_before - 1
    assert body["badge_unverified"] == total_before - 1
    assert body["can_recover"] is True

    # Excluded from review-queue and siblings remain unverified non-income expenses
    after_q = client.get("/api/transactions/review-queue?limit=100").json()
    assert all(c["transaction"]["id"] != tx_id for c in after_q["items"])
    same_merchant_after = [
        t
        for t in client.get("/api/transactions?tx_type=all&limit=500").json()["items"]
        if t["merchant_name"].strip().lower() == merchant.strip().lower()
    ]
    income_siblings = [t for t in same_merchant_after if t["is_income"]]
    assert [t["id"] for t in income_siblings] == [tx_id]

    # Recover undoes is_income, income_source, income_locked, and original confidence cleanly
    rec = client.post("/api/transactions/swipe/recover")
    assert rec.status_code == 200
    rec_body = rec.json()
    assert rec_body["previous_direction"] == "income"
    assert rec_body["restored_count"] == 1
    assert rec_body["matches_active_filter"] is True
    assert rec_body["remaining_unverified"] == total_before
    assert rec_body["badge_unverified"] == total_before
    restored_tx = rec_body["recovered_card"]["transaction"]
    assert restored_tx["id"] == tx_id
    assert restored_tx["is_income"] is False
    assert restored_tx["income_source"] == ""
    assert restored_tx["income_locked"] is False
    assert restored_tx["category_confidence"] == orig_conf


def test_zelle_trailing_reference_normalization_recurring_and_categorization(client: TestClient):
    from datetime import date, timedelta
    from app.database import OWNER_USER_ID, get_db
    from app.providers.base import ProviderTransaction
    from app.providers.plaid_live import PlaidLiveProvider
    from app.services.categorization import clean_zelle_merchant_name, normalize_merchant_key
    from app.services.sync_service import _resolve_category_and_confidence

    # 1. Unit checks across major US bank Zelle formats & safety guards
    assert clean_zelle_merchant_name("Zelle Payment To Wife Jpm999Vvcjwg") == "Zelle Payment To Wife"
    assert (
        clean_zelle_merchant_name("Zelle Payment To Dereck Pirela Jpm99Bx4Q9Ux")
        == "Zelle Payment To Dereck Pirela"
    )
    assert (
        clean_zelle_merchant_name("Quickpay With Zelle Payment To Lilya 8936704609")
        == "Quickpay With Zelle Payment To Lilya"
    )
    assert (
        clean_zelle_merchant_name("Quickpay With Zelle Payment To Alice Keith B. 10932456543")
        == "Quickpay With Zelle Payment To Alice Keith B."
    )
    assert (
        clean_zelle_merchant_name("Zelle payment to JOHN DOE Conf# 9a8b7c6d5")
        == "Zelle payment to JOHN DOE"
    )
    assert (
        clean_zelle_merchant_name("Zelle payment to JOHN DOE Conf# abcdefghi")
        == "Zelle payment to JOHN DOE"
    )
    assert (
        clean_zelle_merchant_name("Zelle Transfer Conf# 9f8e7d6c5; JOHN DOE")
        == "Zelle Transfer JOHN DOE"
    )
    assert (
        clean_zelle_merchant_name("ZELLE TO DOE JOHN ON 08/19 REF #PP012345678")
        == "ZELLE TO DOE JOHN"
    )
    assert (
        clean_zelle_merchant_name("Zelle payment to JOHN DOE - 21495820193")
        == "Zelle payment to JOHN DOE"
    )
    assert (
        clean_zelle_merchant_name("Zelle payment to JOHN DOE#9a8b7c6d")
        == "Zelle payment to JOHN DOE"
    )
    assert (
        clean_zelle_merchant_name("Zelle payment to JOHN DOE (JPM99AB3C4D)")
        == "Zelle payment to JOHN DOE"
    )
    assert (
        clean_zelle_merchant_name("Zelle payment to JOHN DOE JpmAbcDefGhi")
        == "Zelle payment to JOHN DOE"
    )
    # Preserves normal Zelle names, phone-only payees, and non-Zelle merchants
    assert clean_zelle_merchant_name("Zelle to Alex") == "Zelle to Alex"
    assert clean_zelle_merchant_name("Zelle — Elena Home Cleaning") == "Zelle — Elena Home Cleaning"
    assert clean_zelle_merchant_name("Zelle Payment To 1234567890") == "Zelle Payment To 1234567890"
    assert clean_zelle_merchant_name("7-Eleven #12345") == "7-Eleven #12345"

    assert (
        normalize_merchant_key("Zelle Payment To Dereck Pirela Jpm99Bx4Q9Ux")
        == normalize_merchant_key("Zelle Payment To Dereck Pirela Jpm99Atbw5Yu")
        == "zelle payment to dereck pirela"
    )

    # 2. Plaid generic "Zelle" merchant_name falls back to richer `name` preserving payee
    provider = PlaidLiveProvider()
    converted = provider._convert_tx(
        {
            "transaction_id": "plaid_zelle_generic_1",
            "account_id": "acc_chk_1",
            "date": "2026-12-01",
            "amount": 180.0,
            "merchant_name": "Zelle",
            "name": "Zelle Payment To Elena Cleaning Jpm99A1B2C3",
            "original_description": "ZELLE PAYMENT TO ELENA CLEANING JPM99A1B2C3",
            "pending": False,
        },
        {"acc_chk_1": "depository"},
    )
    assert converted is not None
    assert converted.payment_channel == "zelle"
    assert converted.merchant_name == "Zelle Payment To Elena Cleaning Jpm99A1B2C3"

    # 3. End-to-end recurring consensus + Swipe/Expenses categorization ignoring trailing Zelle string
    insts = client.get("/api/providers/institutions").json()
    bank = insts[0]
    link_res = client.post(
        "/api/accounts/link",
        json={
            "provider_institution_id": bank["provider_institution_id"],
            "selected_account_ids": [a["provider_account_id"] for a in bank["accounts"]],
        },
    )
    assert link_res.status_code == 201
    checking_acc = next(a for a in link_res.json()["institution"]["accounts"] if a["type"] == "depository")
    cats = client.get("/api/categories").json()
    home_cat = next(c for c in cats if c["name"] == "Home")
    other_cat = next(c for c in cats if c["name"] == "Other")

    today = date.today()
    zelle_rows = [
        ("tx_zelle_rec_1", (today - timedelta(days=62)).isoformat(), "Zelle Payment To Elena Cleaning Jpm99A1B2C3"),
        ("tx_zelle_rec_2", (today - timedelta(days=32)).isoformat(), "Zelle Payment To Elena Cleaning Jpm99D4E5F6"),
        ("tx_zelle_rec_3", (today - timedelta(days=2)).isoformat(), "Zelle Payment To Elena Cleaning Jpm99G7H8I9"),
    ]
    with get_db() as conn:
        for tx_id, tx_date, m_name in zelle_rows:
            conn.execute(
                """
                INSERT INTO transactions (
                    id, user_id, account_id, provider_tx_id, date, posted_date,
                    merchant_name, raw_description, amount, payment_channel,
                    category_id, category_confidence, bank_category_code,
                    bank_category_label, is_pending, is_transfer, is_income
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'zelle', ?, 20, 'P2P-ZELLE', 'TRANSFER_OUT', 0, 0, 0)
                """,
                (
                    tx_id,
                    OWNER_USER_ID,
                    checking_acc["id"],
                    f"prov_{tx_id}",
                    tx_date,
                    tx_date,
                    m_name,
                    m_name.upper(),
                    175.00,
                    other_cat["id"],
                ),
            )

    # Recurring expenses should unify all 3 payments into a single monthly stream with clean display name
    rec = client.get("/api/recurring")
    assert rec.status_code == 200
    active_streams = rec.json()["items"]
    elena_stream = next(
        (s for s in active_streams if s["merchant_key"] == "zelle payment to elena cleaning"),
        None,
    )
    assert elena_stream is not None
    assert elena_stream["merchant_name"] == "Zelle Payment To Elena Cleaning"
    assert elena_stream["cadence"] == "monthly"
    assert elena_stream["charge_count"] == 3
    assert elena_stream["latest_amount"] == 175.0

    # Same-merchant count ignores the trailing Zelle ID and displays the cleaned payee name
    count_res = client.get("/api/transactions/tx_zelle_rec_3/same-merchant-count")
    assert count_res.status_code == 200
    count_body = count_res.json()
    assert count_body["merchant_name"] == "Zelle Payment To Elena Cleaning"
    assert count_body["other_expense_count"] == 2
    assert count_body["other_unconfirmed_or_different_count"] == 2

    # Swipe review queue recognizes all 3 as the same Zelle payee while keeping default bulk False
    queue_res = client.get("/api/transactions/review-queue?limit=100")
    assert queue_res.status_code == 200
    queue = queue_res.json()
    elena_card = next(c for c in queue["items"] if c["transaction"]["id"] == "tx_zelle_rec_3")
    assert elena_card["same_merchant_count"] == 3
    assert elena_card["same_merchant_label"] == "Zelle Payment To Elena Cleaning"
    assert elena_card["default_apply_same_merchant"] is False

    # Categorizing one Zelle tx with apply_category_to_same_merchant=True propagates to siblings
    # with different trailing strings and stores a clean merchant rule for future syncs
    patch_res = client.patch(
        "/api/transactions/tx_zelle_rec_3",
        json={"category_id": home_cat["id"], "apply_category_to_same_merchant": True},
    )
    assert patch_res.status_code == 200
    assert patch_res.json()["updated_same_merchant_count"] == 2

    with get_db() as conn:
        rows_after = conn.execute(
            "SELECT id, category_id, category_confidence FROM transactions WHERE id IN ('tx_zelle_rec_1','tx_zelle_rec_2','tx_zelle_rec_3')"
        ).fetchall()
        assert len(rows_after) == 3
        for r in rows_after:
            assert r["category_id"] == home_cat["id"]
            assert r["category_confidence"] == 100

        # Next month's synced Zelle tx with a brand-new trailing reference auto-matches the learned rule!
        next_tx = ProviderTransaction(
            provider_tx_id="prov_tx_zelle_rec_4",
            provider_account_id=checking_acc["id"],
            date=today.isoformat(),
            posted_date=today.isoformat(),
            merchant_name="Zelle Payment To Elena Cleaning Jpm99Z9Y8X7",
            raw_description="ZELLE PAYMENT TO ELENA CLEANING JPM99Z9Y8X7",
            amount=175.00,
            payment_channel="zelle",
            suggested_category="Other",
            initial_confidence=20,
        )
        resolved_cat, resolved_conf = _resolve_category_and_confidence(conn, OWNER_USER_ID, next_tx)
        assert resolved_cat == home_cat["id"]
        assert resolved_conf == 100


def test_session_idle_timeout_sliding_window_and_background_header(client: TestClient, monkeypatch):
    from app.security import SESSION_COOKIE_NAME

    # 1. Email OTP mode with 10-minute (600s) sliding inactivity timeout
    monkeypatch.setattr(settings, "owner_email", "owner@example.com")
    monkeypatch.setattr(settings, "allow_console_otp", True)
    monkeypatch.setattr(settings, "auth_required", True)
    monkeypatch.setattr(settings, "session_idle_timeout_seconds", 600)
    init_db(settings.db_path)

    clock = {"now": 1_750_000_000.0}
    monkeypatch.setattr("app.security.time.time", lambda: clock["now"])

    status_before = client.get("/api/auth/status")
    assert status_before.status_code == 200
    assert status_before.json()["idle_timeout_seconds"] == 600
    assert status_before.json()["authenticated"] is False

    # Capture OTP printed by console mode via monkeypatching email sender
    captured_code = {}

    def _fake_send(to_email, code, ttl_minutes):
        captured_code["code"] = code
        return "console"

    monkeypatch.setattr(auth_router, "send_login_passcode", _fake_send)

    req_res = client.post("/api/auth/request-code", json={"email": "owner@example.com"})
    assert req_res.status_code == 200
    ver_res = client.post(
        "/api/auth/verify-code",
        json={"email": "owner@example.com", "code": captured_code["code"]},
    )
    assert ver_res.status_code == 200
    assert ver_res.json()["authenticated"] is True
    assert ver_res.json()["idle_timeout_seconds"] == 600
    set_cookie_header = ver_res.headers.get("set-cookie", "")
    assert "Max-Age=600" in set_cookie_header

    initial_cookie = client.cookies.get(SESSION_COOKIE_NAME)
    assert initial_cookie

    # 2. Background requests (X-SpendLedger-Background: 1) succeed while active,
    #    but MUST NOT extend the sliding idle cookie
    clock["now"] += 300  # +5 min
    bg_res = client.post("/api/sync", headers={"X-SpendLedger-Background": "1"})
    assert bg_res.status_code == 200
    assert "set-cookie" not in bg_res.headers

    # 3. Passive /api/auth/status also does NOT extend the sliding idle cookie
    clock["now"] += 240  # +9 min total
    passive_status = client.get("/api/auth/status")
    assert passive_status.status_code == 200
    assert passive_status.json()["authenticated"] is True
    assert "set-cookie" not in passive_status.headers

    # 4. Active user heartbeat POST /api/auth/touch slides `la` forward and issues refreshed cookie
    clock["now"] += 10  # +9m10s total
    touch_res = client.post("/api/auth/touch")
    assert touch_res.status_code == 200
    assert touch_res.json() == {"ok": True, "idle_timeout_seconds": 600}
    assert "set-cookie" in touch_res.headers
    refreshed_cookie = client.cookies.get(SESSION_COOKIE_NAME)
    assert refreshed_cookie and refreshed_cookie != initial_cookie

    # 5. At +16m40s from login (only 7m30s since touch), user activity still succeeds and slides window
    clock["now"] += 450
    acc_res = client.get("/api/accounts")
    assert acc_res.status_code == 200
    assert "set-cookie" in acc_res.headers
    latest_cookie = client.cookies.get(SESSION_COOKIE_NAME)
    assert latest_cookie and latest_cookie != refreshed_cookie

    # 6. After >10 minutes (605s) of no activity:
    #    (a) Cookie Max-Age=600 auto-expires on the client so requests are unauthorized (401)
    clock["now"] += 605
    auto_expired_res = client.get("/api/accounts")
    assert auto_expired_res.status_code == 401

    #    (b) Even if a stale cookie is replayed directly in the Cookie header, the server
    #        rejects it based on HMAC `la`, explains the 10-minute inactivity timeout, and clears it
    replayed_res = client.get(
        "/api/accounts",
        headers={"Cookie": f"{SESSION_COOKIE_NAME}={latest_cookie}"},
    )
    assert replayed_res.status_code == 401
    assert "10 minutes of inactivity" in replayed_res.json()["detail"]
    set_cookie_clear = replayed_res.headers.get("set-cookie", "").lower()
    assert "max-age=0" in set_cookie_clear or "expires=" in set_cookie_clear

    #    (c) Replaying the stale cookie against /api/auth/status reports the inactivity logout message
    status_expired = client.get(
        "/api/auth/status",
        headers={"Cookie": f"{SESSION_COOKIE_NAME}={latest_cookie}"},
    )
    assert status_expired.status_code == 200
    assert status_expired.json()["authenticated"] is False
    assert "10 minutes of inactivity" in status_expired.json()["message"]

    # 7. Legacy single-user token mode enforces the exact same 10-minute idle TTL
    monkeypatch.setattr(settings, "owner_email", "")
    monkeypatch.setattr(settings, "access_token_hash", hash_password("sl_idle_test_token_12345"))
    login_res = client.post("/api/auth/login", json={"token": "sl_idle_test_token_12345"})
    assert login_res.status_code == 200
    assert login_res.json()["authenticated"] is True
    legacy_cookie = client.cookies.get(SESSION_COOKIE_NAME)
    assert legacy_cookie

    clock["now"] += 601
    assert client.get("/api/accounts").status_code == 401
    legacy_replayed = client.get(
        "/api/accounts",
        headers={"Cookie": f"{SESSION_COOKIE_NAME}={legacy_cookie}"},
    )
    assert legacy_replayed.status_code == 401
    assert "inactivity" in legacy_replayed.json()["detail"].lower()


def test_device_bound_session_persists_while_open_and_rejects_other_devices_or_closed_window(
    client: TestClient, monkeypatch
):
    from app.security import SESSION_COOKIE_NAME

    monkeypatch.setattr(settings, "owner_email", "owner@example.com")
    monkeypatch.setattr(settings, "allow_console_otp", True)
    monkeypatch.setattr(settings, "auth_required", True)
    monkeypatch.setattr(settings, "session_idle_timeout_seconds", 0)
    monkeypatch.setattr(settings, "session_cookie_persistent", False)
    init_db(settings.db_path)

    clock = {"now": 1_760_000_000.0}
    monkeypatch.setattr("app.security.time.time", lambda: clock["now"])

    # Default auth status reports idle_timeout_seconds=0 and device_bound=True
    st0 = client.get("/api/auth/status")
    assert st0.status_code == 200
    assert st0.json()["idle_timeout_seconds"] == 0
    assert st0.json()["device_bound"] is True
    assert st0.json()["authenticated"] is False

    captured = {}

    def _fake_send(to_email, code, ttl_minutes):
        captured["code"] = code
        return "console"

    monkeypatch.setattr(auth_router, "send_login_passcode", _fake_send)

    device_id = "dev_iphone_primary_12345678"
    iphone_ua = "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.0 Mobile/15E148 Safari/604.1"

    assert client.post("/api/auth/request-code", json={"email": "owner@example.com"}).status_code == 200
    ver = client.post(
        "/api/auth/verify-code",
        json={"email": "owner@example.com", "code": captured["code"]},
        headers={"X-SpendLedger-Device-Id": device_id, "User-Agent": iphone_ua},
    )
    assert ver.status_code == 200
    ver_body = ver.json()
    assert ver_body["authenticated"] is True
    assert ver_body["device_bound"] is True
    proof = ver_body["session_proof"]
    assert len(proof) >= 24

    # Cookie MUST be a browser session-only cookie (no Max-Age or Expires) so closing app/reboot clears it
    set_cookie = ver.headers.get("set-cookie", "")
    assert f"{SESSION_COOKIE_NAME}=" in set_cookie
    assert "httponly" in set_cookie.lower()
    assert "max-age=" not in set_cookie.lower()
    assert "expires=" not in set_cookie.lower()

    session_cookie = client.cookies.get(SESSION_COOKIE_NAME)
    assert session_cookie

    # Verify tracked session row in SQLite
    with get_db() as conn:
        row = conn.execute(
            "SELECT device_id, device_label, binding_hash, revoked_at FROM user_sessions LIMIT 1"
        ).fetchone()
        assert row is not None
        assert row["device_id"] == device_id
        assert row["device_label"] == "iPhone · Safari"
        assert len(row["binding_hash"]) == 64
        assert row["revoked_at"] is None

    bound_headers = {
        "X-SpendLedger-Device-Id": device_id,
        "X-SpendLedger-Session-Proof": proof,
        "Cookie": f"{SESSION_COOKIE_NAME}={session_cookie}",
    }

    # Stays logged in persistently while open — even after 4 hours of zero activity!
    clock["now"] += 4 * 3600
    ok_after_4h = client.get("/api/accounts", headers=bound_headers)
    assert ok_after_4h.status_code == 200
    assert "set-cookie" not in ok_after_4h.headers  # no unnecessary cookie rewrites

    status_open = client.get("/api/auth/status", headers=bound_headers)
    assert status_open.status_code == 200
    assert status_open.json()["authenticated"] is True
    assert status_open.json()["session_proof"] == ""  # never re-exposes proof on /status

    # Simulated app/browser close or reboot (sessionStorage wiped -> missing session proof) is rejected
    closed_headers = {
        "X-SpendLedger-Device-Id": device_id,
        "Cookie": f"{SESSION_COOKIE_NAME}={session_cookie}",
    }
    closed_acc = client.get("/api/accounts", headers=closed_headers)
    assert closed_acc.status_code == 401

    closed_status = client.get("/api/auth/status", headers=closed_headers)
    assert closed_status.status_code == 200
    assert closed_status.json()["authenticated"] is False

    # Stolen cookie replayed from a different device is rejected even with the same proof
    other_device_headers = {
        "X-SpendLedger-Device-Id": "dev_other_laptop_99999999",
        "X-SpendLedger-Session-Proof": proof,
        "Cookie": f"{SESSION_COOKIE_NAME}={session_cookie}",
    }
    assert client.get("/api/accounts", headers=other_device_headers).status_code == 401

    # Manual logout revokes the server-side session row immediately so cookie replay fails
    logout_res = client.post("/api/auth/logout", headers=bound_headers)
    assert logout_res.status_code == 200
    assert logout_res.json()["authenticated"] is False

    assert client.get("/api/accounts", headers=bound_headers).status_code == 401
    with get_db() as conn:
        row_after = conn.execute("SELECT revoked_at FROM user_sessions LIMIT 1").fetchone()
        assert row_after["revoked_at"] is not None

    # Legacy access-token mode also supports device-bound session-only logins
    monkeypatch.setattr(settings, "owner_email", "")
    monkeypatch.setattr(settings, "access_token_hash", hash_password("sl_device_bound_token_999"))
    tok_login = client.post(
        "/api/auth/login",
        json={"token": "sl_device_bound_token_999"},
        headers={"X-SpendLedger-Device-Id": device_id},
    )
    assert tok_login.status_code == 200
    tok_proof = tok_login.json()["session_proof"]
    assert tok_proof
    tok_cookie = client.cookies.get(SESSION_COOKIE_NAME)
    assert "max-age=" not in tok_login.headers.get("set-cookie", "").lower()

    clock["now"] += 6 * 3600
    assert (
        client.get(
            "/api/accounts",
            headers={
                "X-SpendLedger-Device-Id": device_id,
                "X-SpendLedger-Session-Proof": tok_proof,
                "Cookie": f"{SESSION_COOKIE_NAME}={tok_cookie}",
            },
        ).status_code
        == 200
    )
    assert (
        client.get(
            "/api/accounts",
            headers={
                "X-SpendLedger-Device-Id": device_id,
                "Cookie": f"{SESSION_COOKIE_NAME}={tok_cookie}",
            },
        ).status_code
        == 401
    )


def test_overview_summary_custom_date_range(client: TestClient):
    """Verify GET /api/summary?period=custom with full-year, single-month, arbitrary N-day,
    single-bound ranges, anchored 6-month trend, account_type filter, and 400 validation."""
    from app.database import get_db

    cats = {c["name"]: c["id"] for c in client.get("/api/categories").json()}
    cat_dining = cats["Restaurants"]
    cat_other = cats["Other"]

    with get_db() as conn:
        conn.execute(
            """
            INSERT INTO institutions (
                id, user_id, provider_item_id, provider_institution_id, name,
                provider_type, status, created_at
            )
            VALUES ('inst_ov', 'usr_owner', 'item_ov', 'ins_ov', 'Demo Bank', 'plaid', 'connected', '2025-01-01T00:00:00Z')
            """
        )
        conn.execute(
            """
            INSERT INTO accounts (
                id, user_id, institution_id, provider_account_id, name, mask, type, subtype, current_balance
            )
            VALUES
                ('acc_ov_cc', 'usr_owner', 'inst_ov', 'pa_ov_cc', 'Sapphire', '1111', 'credit', 'credit card', 500.0),
                ('acc_ov_chk', 'usr_owner', 'inst_ov', 'pa_ov_chk', 'Checking', '2222', 'depository', 'checking', 4000.0)
            """
        )
        rows = [
            # 2025 baseline year
            ("tx_25_din", "acc_ov_cc", "2025-06-15", "Cafe 2025", 200.00, 0, 0, cat_dining),
            ("tx_25_inc", "acc_ov_chk", "2025-06-20", "Payroll 2025", -1000.00, 1, 0, cat_other),
            # 2026 transactions
            ("tx_26_may", "acc_ov_cc", "2026-06-05", "Prior Window Coffee", 50.00, 0, 0, cat_dining),
            ("tx_26_jun_cc", "acc_ov_cc", "2026-06-12", "Mid June Dinner", 100.00, 0, 0, cat_dining),
            ("tx_26_jun_chk", "acc_ov_chk", "2026-06-15", "Zelle Split", 40.00, 0, 0, cat_other),
            ("tx_26_oct", "acc_ov_cc", "2026-10-10", "Oct Groceries", 80.00, 0, 0, cat_dining),
            ("tx_26_nov", "acc_ov_cc", "2026-11-18", "Nov Groceries", 120.00, 0, 0, cat_dining),
            ("tx_26_dec_inc", "acc_ov_chk", "2026-12-01", "Payroll 2026", -1500.00, 1, 0, cat_other),
            # Transfer (must always be excluded)
            ("tx_26_tr", "acc_ov_chk", "2026-06-14", "Transfer", 999.00, 0, 1, cat_other),
            # 2027 transaction (outside 2026 custom ranges)
            ("tx_27_jan", "acc_ov_cc", "2027-01-01", "New Year Brunch", 75.00, 0, 0, cat_dining),
        ]
        for tid, acc, dt, merch, amt, is_inc, is_tr, cid in rows:
            conn.execute(
                """
                INSERT INTO transactions (
                    id, user_id, account_id, provider_tx_id, date, posted_date,
                    merchant_name, raw_description, amount, payment_channel,
                    category_id, category_confidence, is_pending, is_transfer, is_income
                )
                VALUES (?, 'usr_owner', ?, ?, ?, ?, ?, ?, ?, 'card', ?, 100, 0, ?, ?)
                """,
                (tid, acc, f"p_{tid}", dt, dt, merch, merch, amt, cid, is_tr, is_inc),
            )

    # 1. Full-year 2026 custom range -> compares against full-year 2025, 6-mo trend anchored to Dec 2026
    yr_res = client.get("/api/summary?period=custom&start_date=2026-01-01&end_date=2026-12-31")
    assert yr_res.status_code == 200
    yr_data = yr_res.json()
    assert yr_data["period"] == "custom"
    assert yr_data["start_date"] == "2026-01-01"
    assert yr_data["end_date"] == "2026-12-31"
    assert yr_data["total_spend"] == 390.0  # 50 + 100 + 40 + 80 + 120 (transfer & 2027 excluded)
    assert yr_data["previous_period_spend"] == 200.0
    assert yr_data["delta_percent"] == 95.0
    assert yr_data["total_income"] == 1500.0
    assert yr_data["previous_period_income"] == 1000.0
    assert yr_data["income_delta_percent"] == 50.0
    assert [m["month"] for m in yr_data["monthly_trend"]] == [
        "2026-07",
        "2026-08",
        "2026-09",
        "2026-10",
        "2026-11",
        "2026-12",
    ]
    trend_by_month = {m["month"]: m["total"] for m in yr_data["monthly_trend"]}
    assert trend_by_month["2026-10"] == 80.0
    assert trend_by_month["2026-11"] == 120.0

    # 2. Single calendar month custom range (Nov 2026) -> compares against full Oct 2026
    nov_res = client.get("/api/summary?period=custom&start_date=2026-11-01&end_date=2026-11-30")
    assert nov_res.status_code == 200
    nov_data = nov_res.json()
    assert nov_data["total_spend"] == 120.0
    assert nov_data["previous_period_spend"] == 80.0
    assert nov_data["delta_percent"] == 50.0

    # 3. Arbitrary 10-day range + credit-only account_type filter
    ten_res = client.get(
        "/api/summary?period=custom&start_date=2026-06-10&end_date=2026-06-19&account_type=credit"
    )
    assert ten_res.status_code == 200
    ten_data = ten_res.json()
    assert ten_data["total_spend"] == 100.0  # excludes checking Zelle $40 and transfer
    assert ten_data["previous_period_spend"] == 50.0  # 2026-05-31 .. 2026-06-09
    assert ten_data["delta_percent"] == 100.0

    # 4. Single-bound custom queries work cleanly
    end_only = client.get("/api/summary?period=custom&end_date=2025-12-31")
    assert end_only.status_code == 200
    assert end_only.json()["total_spend"] == 200.0
    assert end_only.json()["delta_percent"] is None

    # 5. Validation errors return HTTP 400
    assert client.get("/api/summary?period=custom").status_code == 400
    assert client.get("/api/summary?period=custom&start_date=2026-08-10&end_date=2026-08-01").status_code == 400
    assert client.get("/api/summary?period=custom&start_date=2026-02-31&end_date=2026-03-01").status_code == 400


def test_perks_year_presets_and_custom_date_range(client: TestClient):
    """Verify Perks YTD, full historical years (2026, 2025, etc.), custom sub-year & cross-year
    date ranges, transaction clipping, available_years discovery, and mutation query preservation."""
    from app.database import get_db

    cats = {c["name"]: c["id"] for c in client.get("/api/categories").json()}
    cat_other = cats["Other"]

    with get_db() as conn:
        conn.execute(
            """
            INSERT INTO institutions (
                id, user_id, provider_item_id, provider_institution_id, name,
                provider_type, status, created_at
            )
            VALUES
                ('inst_pk2_amex', 'usr_owner', 'item_pk2_amex', 'ins_amex', 'American Express', 'plaid', 'connected', '2023-01-01T00:00:00Z'),
                ('inst_pk2_chase', 'usr_owner', 'item_pk2_chase', 'ins_chase', 'Chase', 'plaid', 'connected', '2023-01-01T00:00:00Z')
            """
        )
        conn.execute(
            """
            INSERT INTO accounts (
                id, user_id, institution_id, provider_account_id, name, mask, type, subtype, current_balance
            )
            VALUES
                ('acc_pk2_plat', 'usr_owner', 'inst_pk2_amex', 'pa_pk2_plat', 'Platinum Card', '1008', 'credit', 'credit card', 900.0),
                ('acc_pk2_csr', 'usr_owner', 'inst_pk2_chase', 'pa_pk2_csr', 'Sapphire Reserve', '7777', 'credit', 'credit card', 450.0)
            """
        )
        tx_rows = [
            # 2023 transaction (should surface 2023 in available_years)
            ("tx_p2_23_dig", "acc_pk2_plat", "2023-05-10", "AMEX DIGITAL ENTERTAINMENT", "NYTIMES CREDIT", -20.00),
            # 2025 transactions
            ("tx_p2_25_dig_nov", "acc_pk2_plat", "2025-11-12", "AMEX DIGITAL ENTERTAINMENT", "DISNEY+ DIGITAL CREDIT", -25.00),
            ("tx_p2_25_resy_q4", "acc_pk2_plat", "2025-10-20", "AMEX RESY CREDIT", "RESY DINING CREDIT", -100.00),
            # 2026 H1 transactions
            ("tx_p2_26_dig_feb", "acc_pk2_plat", "2026-02-14", "AMEX DIGITAL ENTERTAINMENT", "NYTIMES DIGITAL CREDIT", -25.00),
            ("tx_p2_26_resy_q1", "acc_pk2_plat", "2026-03-10", "AMEX RESY CREDIT", "RESY DINING CREDIT", -75.00),
            # 2026 H2 transactions
            ("tx_p2_26_dig_nov", "acc_pk2_plat", "2026-11-18", "AMEX DIGITAL ENTERTAINMENT", "DISNEY+ DIGITAL CREDIT", -25.00),
            ("tx_p2_26_clr_dec", "acc_pk2_plat", "2026-12-12", "AMEX CLEAR CREDIT", "AMEX CLEAR+ CREDIT", -209.00),
            # CSR 2026 billable year (Jun 1, 2026 - May 31, 2027)
            ("tx_p2_26_csr_trv", "acc_pk2_csr", "2026-07-05", "CHASE TRAVEL CREDIT", "ANNUAL TRAVEL CREDIT", -300.00),
            # 2027 YTD transaction
            ("tx_p2_27_dig_jan", "acc_pk2_plat", "2027-01-01", "AMEX DIGITAL ENTERTAINMENT", "NYTIMES DIGITAL CREDIT", -25.00),
        ]
        for tid, acc, dt, merch, raw, amt in tx_rows:
            conn.execute(
                """
                INSERT INTO transactions (
                    id, user_id, account_id, provider_tx_id, date, posted_date,
                    merchant_name, raw_description, amount, payment_channel,
                    category_id, category_confidence, is_pending, is_transfer
                )
                VALUES (?, 'usr_owner', ?, ?, ?, ?, ?, ?, ?, 'card', ?, 100, 0, 0)
                """,
                (tid, acc, f"p_{tid}", dt, dt, merch, raw, amt, cat_other),
            )

    r1 = client.post(
        "/api/perks/cards?as_of=2027-01-01",
        json={"template_id": "amex_platinum", "account_id": "acc_pk2_plat"},
    )
    assert r1.status_code == 201
    r2 = client.post(
        "/api/perks/cards?as_of=2027-01-01",
        json={
            "template_id": "chase_sapphire_reserve",
            "account_id": "acc_pk2_csr",
            "renewal_month": 6,
            "renewal_day": 1,
        },
    )
    assert r2.status_code == 201

    # 1. Default YTD on 2027-01-01
    ytd_dash = r2.json()
    assert ytd_dash["period_mode"] == "ytd"
    assert ytd_dash["is_historical"] is False
    assert ytd_dash["start_date"] == "2027-01-01"
    assert ytd_dash["end_date"] == "2027-01-01"
    assert ytd_dash["available_years"] == [2026, 2025, 2024, 2023]
    ytd_plat = next(c for c in ytd_dash["cards"] if c["template_id"] == "amex_platinum")
    assert ytd_plat["ytd_redeemed"] == 25.0  # Only 2027-01-01 digital entertainment credit

    # 2. Full historical year 2026
    y26_res = client.get("/api/perks?as_of=2027-01-01&year=2026")
    assert y26_res.status_code == 200
    y26 = y26_res.json()
    assert y26["period_mode"] == "year"
    assert y26["is_historical"] is True
    assert y26["start_date"] == "2026-01-01"
    assert y26["end_date"] == "2026-12-31"
    assert y26["expiring_soon_count"] == 0
    assert y26["total_available_now"] == 0.0

    plat_26 = next(c for c in y26["cards"] if c["template_id"] == "amex_platinum")
    perks_26 = {p["name"]: p for p in plat_26["perks"]}
    # Digital Entertainment matched Feb ($25) + Nov ($25) = $50, both listed in matched_transactions
    dig_26 = perks_26["Digital Entertainment Credit"]
    assert dig_26["cycle_used"] == 50.0
    assert dig_26["ytd_redeemed"] == 50.0
    assert len(dig_26["matched_transactions"]) == 2
    assert all(not seg["is_future"] for seg in dig_26["cycle_periods"])
    # CLEAR+ ($209) + Resy ($75) + Digital ($50) = $334.0
    assert plat_26["ytd_redeemed"] == 334.0
    assert plat_26["period_potential"] == plat_26["annual_potential"]

    csr_26 = next(c for c in y26["cards"] if c["template_id"] == "chase_sapphire_reserve")
    csr_travel_26 = next(p for p in csr_26["perks"] if p["name"] == "Annual Travel Credit")
    assert csr_travel_26["period_key"] == "anniv:2026-06-01"
    assert csr_travel_26["cycle_used"] == 300.0

    # 3. Historical year 2025 isolates 2025 credits only
    y25 = client.get("/api/perks?as_of=2027-01-01&year=2025").json()
    assert y25["period_mode"] == "year"
    assert y25["is_historical"] is True
    plat_25 = next(c for c in y25["cards"] if c["template_id"] == "amex_platinum")
    assert plat_25["ytd_redeemed"] == 125.0  # $25 Nov digital + $100 Q4 Resy

    # 4. Mutating manual usage while viewing year=2026 preserves year=2026 and evaluates Dec $35 bonus
    uber_26 = perks_26["Uber Cash"]
    log_dec_res = client.put(
        f"/api/perks/items/{uber_26['id']}/usage?as_of=2027-01-01&year=2026",
        json={"period_key": "2026-12", "manual_amount": 20.0, "note": "Partial Dec ride"},
    )
    assert log_dec_res.status_code == 200
    log_dec_dash = log_dec_res.json()
    assert log_dec_dash["period_mode"] == "year"
    assert log_dec_dash["start_date"] == "2026-01-01"
    plat_26_after = next(c for c in log_dec_dash["cards"] if c["template_id"] == "amex_platinum")
    uber_26_after = next(p for p in plat_26_after["perks"] if p["id"] == uber_26["id"])
    assert uber_26_after["cycle_used"] == 20.0
    dec_seg = next(s for s in uber_26_after["cycle_periods"] if s["period_key"] == "2026-12")
    assert dec_seg["allowance"] == 35.0
    assert dec_seg["used_amount"] == 20.0
    assert dec_seg["status"] == "partial"  # Not falsely marked full against Jan's $15 allowance!
    assert plat_26_after["ytd_redeemed"] == 354.0

    # 5. Custom sub-year range: H1 2026 (2026-01-01 .. 2026-06-30)
    h1_res = client.get(
        "/api/perks?as_of=2027-01-01&start_date=2026-01-01&end_date=2026-06-30"
    )
    assert h1_res.status_code == 200
    h1 = h1_res.json()
    assert h1["period_mode"] == "custom"
    assert h1["is_historical"] is True
    plat_h1 = next(c for c in h1["cards"] if c["template_id"] == "amex_platinum")
    perks_h1 = {p["name"]: p for p in plat_h1["perks"]}
    # Uber Cash: 6 months (Jan-Jun) * $15 = $90
    assert len(perks_h1["Uber Cash"]["cycle_periods"]) == 6
    assert perks_h1["Uber Cash"]["cycle_total"] == 90.0
    # Resy: 2 quarters (Q1, Q2) = $200, matched Q1 $75
    assert [s["period_key"] for s in perks_h1["Resy Dining Credit"]["cycle_periods"]] == [
        "2026-Q1",
        "2026-Q2",
    ]
    assert perks_h1["Resy Dining Credit"]["cycle_used"] == 75.0
    # CLEAR+: Dec 2026 credit MUST be clipped out of H1 2026!
    assert perks_h1["CLEAR+ Membership Credit"]["cycle_used"] == 0.0
    # Digital Entertainment: Feb $25 included, Nov $25 excluded
    assert perks_h1["Digital Entertainment Credit"]["cycle_used"] == 25.0
    assert plat_h1["ytd_redeemed"] == 100.0  # $75 Resy + $25 Digital
    assert plat_h1["period_potential"] < plat_h1["annual_potential"]

    # 6. Cross-year custom range: Oct 1, 2025 .. Mar 31, 2026
    cross_res = client.get(
        "/api/perks?as_of=2027-01-01&start_date=2025-10-01&end_date=2026-03-31"
    )
    assert cross_res.status_code == 200
    cross = cross_res.json()
    assert cross["period_mode"] == "custom"
    plat_cross = next(c for c in cross["cards"] if c["template_id"] == "amex_platinum")
    perks_cross = {p["name"]: p for p in plat_cross["perks"]}
    assert [s["period_key"] for s in perks_cross["Resy Dining Credit"]["cycle_periods"]] == [
        "2025-Q4",
        "2026-Q1",
    ]
    assert [s["short_label"] for s in perks_cross["Resy Dining Credit"]["cycle_periods"]] == [
        "Q4 '25",
        "Q1 '26",
    ]
    assert perks_cross["Resy Dining Credit"]["cycle_used"] == 175.0  # $100 (2025-Q4) + $75 (2026-Q1)
    assert [s["period_key"] for s in perks_cross["Digital Entertainment Credit"]["cycle_periods"]] == [
        "2025-10",
        "2025-11",
        "2025-12",
        "2026-01",
        "2026-02",
        "2026-03",
    ]
    assert perks_cross["Digital Entertainment Credit"]["cycle_used"] == 50.0  # Nov 2025 + Feb 2026

    # 7. Validation errors return HTTP 400
    assert client.get("/api/perks?start_date=2026-08-01&end_date=2026-07-01").status_code == 400
    assert client.get("/api/perks?start_date=2026-02-31&end_date=2026-03-01").status_code == 400
    assert client.get("/api/perks?start_date=2010-01-01&end_date=2026-12-31").status_code == 400



