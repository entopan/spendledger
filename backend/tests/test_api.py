import json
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

    # 4. Verify mapping: Payroll excluded as transfer, Zelle kept as low-conf spending, Amazon capped at 48%
    txs = client.get("/api/transactions").json()["items"]
    assert len(txs) == 3  # Payroll excluded from spending
    by_merchant = {t["merchant_name"]: t for t in txs}
    assert by_merchant["Trader Joe's"]["category_name"] == "Groceries"
    assert by_merchant["Trader Joe's"]["category_confidence"] == 92
    assert by_merchant["Trader Joe's"]["bank_category_label"] == "FOOD_AND_DRINK_GROCERIES"
    assert by_merchant["Zelle to Alex"]["payment_channel"] == "zelle"
    assert by_merchant["Zelle to Alex"]["category_confidence"] <= 25
    assert by_merchant["Amazon"]["category_name"] == "Shopping"
    assert by_merchant["Amazon"]["category_confidence"] == 48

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





