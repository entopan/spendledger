import json
import httpx
import pytest
from fastapi.testclient import TestClient

from app.config import settings
from app.database import get_db, init_db
from app.main import app
from app.providers.plaid_live import PlaidLiveProvider
from app.routers import accounts as accounts_router
from app.security import ENCRYPTED_PREFIX, generate_access_token, hash_password, login_rate_limiter


@pytest.fixture()
def client(tmp_path, monkeypatch):
    db_file = tmp_path / "test_spending.db"
    monkeypatch.setattr(settings, "db_path", str(db_file))
    monkeypatch.setattr(settings, "access_token_hash", "")
    monkeypatch.setattr(settings, "access_token", "")
    monkeypatch.setattr(settings, "auth_username", "")
    monkeypatch.setattr(settings, "auth_password_hash", "")
    monkeypatch.setattr(settings, "auth_password", "")
    monkeypatch.setattr(settings, "auth_required", False)
    monkeypatch.setattr(settings, "plaid_env", "sandbox")
    monkeypatch.setattr(settings, "session_secret", "test-session-secret-for-pytest-only")
    monkeypatch.setattr(settings, "encryption_key", "test-encryption-key-for-pytest-only")
    login_rate_limiter.reset()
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

    next_queue = client.get("/api/transactions/review-queue?limit=100").json()["items"]
    next_ids = [item["transaction"]["id"] for item in next_queue]
    assert c0["transaction"]["id"] not in next_ids
    assert c1["transaction"]["id"] not in next_ids
    assert c2["transaction"]["id"] in next_ids
    assert next_ids[0] != c2["transaction"]["id"]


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


