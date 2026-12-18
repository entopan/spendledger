from datetime import date, timedelta

from app.providers.base import (
    BankSyncProvider,
    ProviderAccount,
    ProviderInstitution,
    ProviderSyncBatch,
    ProviderTransaction,
)


def _clamp_day(year: int, month: int, day: int) -> date:
    """Return a valid date in (year, month), clamping day to month length."""
    if month == 12:
        next_month = date(year + 1, 1, 1)
    else:
        next_month = date(year, month + 1, 1)
    last_day = (next_month - timedelta(days=1)).day
    return date(year, month, min(day, last_day))


def _months_back(today: date, offset: int) -> tuple[int, int]:
    """Return (year, month) for `offset` months before today."""
    total_months = today.year * 12 + (today.month - 1) - offset
    return total_months // 12, (total_months % 12) + 1


# Catalog of clearly labeled fake institutions for safe local prototyping.
MOCK_CATALOG: list[ProviderInstitution] = [
    ProviderInstitution(
        provider_institution_id="mock_atlas_bank",
        name="Atlas Demo Bank (Fake)",
        tagline="Checking (Zelle, Venmo, Checks) + Everyday Rewards Credit Card",
        accent_color="#0F766E",
        accounts=[
            ProviderAccount(
                provider_account_id="mock_acc_atlas_checking",
                name="Atlas Total Checking",
                mask="7732",
                type="depository",
                subtype="checking",
                current_balance=8420.55,
            ),
            ProviderAccount(
                provider_account_id="mock_acc_atlas_card",
                name="Atlas Everyday Credit Card",
                mask="4821",
                type="credit",
                subtype="credit card",
                current_balance=1942.30,
            ),
        ],
    ),
    ProviderInstitution(
        provider_institution_id="mock_meridian_card",
        name="Meridian Rewards (Fake)",
        tagline="Dining & Groceries Credit Card",
        accent_color="#B07D3B",
        accounts=[
            ProviderAccount(
                provider_account_id="mock_acc_meridian_gold",
                name="Meridian Gold Card",
                mask="1008",
                type="credit",
                subtype="credit card",
                current_balance=1284.65,
            ),
        ],
    ),
    ProviderInstitution(
        provider_institution_id="mock_summit_card",
        name="Summit Financial (Fake)",
        tagline="Travel & Home Improvement Credit Card",
        accent_color="#3B6E8C",
        accounts=[
            ProviderAccount(
                provider_account_id="mock_acc_summit_reserve",
                name="Summit Travel Reserve",
                mask="9314",
                type="credit",
                subtype="credit card",
                current_balance=865.40,
            ),
        ],
    ),
]


# Recurring monthly templates per mock account:
# (key, day_of_month, merchant, raw_desc, base_amount, channel, category, bank_code, bank_label, confidence, is_transfer)
TemplateRow = tuple[str, int, str, str, float, str, str, str, str, int, bool]

ACCOUNT_MONTHLY_TEMPLATES: dict[str, list[TemplateRow]] = {
    "mock_acc_atlas_checking": [
        ("payroll_1", 1, "Acme Corp Payroll", "ACH DIRECT DEPOSIT ACME CORP PAYROLL", -3250.00, "ach", "Other", "INCOME", "INCOME_WAGES", 99, False),
        ("rent", 1, "Oakridge Apartments", "ACH DEBIT OAKRIDGE RESIDENTIAL RENT", 2450.00, "ach", "Home", "ACH-6513", "RENT_AND_UTILITIES_RENT", 92, False),
        ("util", 6, "Pacific Gas & Electric", "ACH DEBIT PG&E ELECTRICITY BILL", 142.80, "ach", "Home", "ACH-4900", "RENT_AND_UTILITIES_GAS_AND_ELECTRICITY", 88, False),
        ("zelle_clean", 9, "Zelle — Elena Home Cleaning", "ZELLE PAYMENT TO ELENA M. CLEANING", 160.00, "zelle", "Home", "P2P-ZELLE", "TRANSFER_OUT_ACCOUNT_TRANSFER", 34, False),
        ("venmo_dinner", 14, "Venmo — Dinner Split", "VENMO PAYMENT 948201948", 54.50, "venmo", "Restaurants", "P2P-VENMO", "TRANSFER_OUT_VENMO", 22, False),
        ("payroll_2", 15, "Acme Corp Payroll", "ACH DIRECT DEPOSIT ACME CORP PAYROLL", -3250.00, "ach", "Other", "INCOME", "INCOME_WAGES", 99, False),
        ("check_yard", 19, "Check #1042 — Landscaping", "CHECK #1042 CLEARED", 135.00, "check", "Home", "CHK-DEBIT", "GENERAL_SERVICES_CHECK", 18, False),
        ("zelle_tutor", 23, "Zelle — Mike Handyman", "ZELLE PAYMENT TO MIKE R. REPAIR", 95.00, "zelle", "Home", "P2P-ZELLE", "TRANSFER_OUT_ACCOUNT_TRANSFER", 30, False),
        ("venmo_misc", 26, "Venmo — Weekend Tickets", "VENMO PAYMENT 551029381", 42.00, "venmo", "Other", "P2P-VENMO", "TRANSFER_OUT_VENMO", 15, False),
        ("interest_1", 28, "Atlas Savings Interest", "MONTHLY INTEREST PAID APY", -24.50, "ach", "Other", "INCOME", "INCOME_INTEREST_EARNED", 99, False),
        ("cc_pay_1", 15, "Atlas Card AutoPay", "ONLINE PAYMENT TO ATLAS CARD 4821", 1650.00, "ach", "Other", "ACH-CCPAY", "LOAN_PAYMENTS_CREDIT_CARD_PAYMENT", 96, False),
        ("cc_pay_2", 20, "Meridian Card Payment", "ACH PAYMENT MERIDIAN GOLD 1008", 1120.00, "ach", "Other", "ACH-CCPAY", "LOAN_PAYMENTS_CREDIT_CARD_PAYMENT", 96, False),
    ],
    "mock_acc_atlas_card": [
        ("tjs_1", 2, "Trader Joe's", "TRADER JOE S #142 SAN FRANCISCO CA", 88.45, "card", "Groceries", "MCC-5411", "FOOD_AND_DRINK_GROCERIES", 91, False),
        ("coffee_1", 4, "Blue Bottle Coffee", "BLUE BOTTLE COFFEE MARKET ST", 12.75, "card", "Restaurants", "MCC-5814", "FOOD_AND_DRINK_COFFEE", 84, False),
        ("amazon_1", 8, "Amazon Marketplace", "AMZN MKTP US*2K81A90", 67.90, "card", "Shopping", "MCC-5942", "GENERAL_MERCHANDISE_ONLINE_MARKETPLACES", 46, False),
        ("tjs_2", 12, "Whole Foods Market", "WHOLEFDS MKT 10294", 118.20, "card", "Groceries", "MCC-5411", "FOOD_AND_DRINK_GROCERIES", 92, False),
        ("cc_pay_1_in", 16, "Payment Thank You — Atlas Checking", "ONLINE PAYMENT - THANK YOU", -1650.00, "ach", "Other", "ACH-CCPAY", "LOAN_PAYMENTS_CREDIT_CARD_PAYMENT", 96, False),
        ("lyft_1", 16, "Lyft", "LYFT *RIDE TUE 6PM", 28.40, "card", "Travel", "MCC-4121", "TRANSPORTATION_TAXIS_AND_RIDE_SHARES", 78, False),
        ("target_1", 21, "Target", "TARGET T-2194 HOUSEHOLD", 74.15, "card", "Shopping", "MCC-5311", "GENERAL_MERCHANDISE_SUPERSTORES", 42, False),
        ("gym", 24, "Equinox Fitness", "RECURRING CARD CHARGE EQUINOX", 185.00, "card", "Other", "MCC-7997", "PERSONAL_CARE_GYMS_AND_FITNESS_CENTERS", 64, False),
        ("netflix", 27, "Streaming Bundle", "DIGITAL SUBSCRIPTION MEDIA", 24.99, "card", "Other", "MCC-4899", "ENTERTAINMENT_TV_AND_MOVIES", 68, False),
    ],
    "mock_acc_meridian_gold": [
        ("wf_1", 3, "Whole Foods Market", "WHOLE FOODS MKT #1024", 134.60, "card", "Groceries", "MCC-5411", "FOOD_AND_DRINK_GROCERIES", 93, False),
        ("ramen", 5, "Marufuku Ramen", "SQ *MARUFUKU RAMEN SF", 48.50, "card", "Restaurants", "MCC-5812", "FOOD_AND_DRINK_RESTAURANT", 89, False),
        ("costco", 10, "Costco Wholesale", "COSTCO WHSE #0471", 196.35, "card", "Groceries", "MCC-5300", "GENERAL_MERCHANDISE_SUPERSTORES", 48, False),
        ("bistro", 15, "Nopa Bistro", "TST* NOPA RESTAURANT", 124.80, "card", "Restaurants", "MCC-5812", "FOOD_AND_DRINK_RESTAURANT", 90, False),
        ("tjs_m", 18, "Trader Joe's", "TRADER JOE S #088", 79.10, "card", "Groceries", "MCC-5411", "FOOD_AND_DRINK_GROCERIES", 92, False),
        ("cc_pay_2_in", 21, "Payment Thank You — Atlas Checking", "ONLINE PAYMENT - THANK YOU", -1120.00, "ach", "Other", "ACH-CCPAY", "LOAN_PAYMENTS_CREDIT_CARD_PAYMENT", 96, False),
        ("sushi", 22, "Omakase Kitchen", "TST* OMAKASE KITCHEN", 92.40, "card", "Restaurants", "MCC-5812", "FOOD_AND_DRINK_RESTAURANT", 88, False),
        ("bakery", 25, "Tartine Bakery", "SQ *TARTINE BAKERY", 26.75, "card", "Restaurants", "MCC-5462", "FOOD_AND_DRINK_COFFEE", 72, False),
    ],
    "mock_acc_summit_reserve": [
        ("hd", 4, "The Home Depot", "THE HOME DEPOT #0642", 148.90, "card", "Home", "MCC-5200", "HOME_IMPROVEMENT_HARDWARE", 86, False),
        ("airline", 11, "United Airlines", "UNITED AIRLINES 016249102", 342.00, "card", "Travel", "MCC-3000", "TRAVEL_FLIGHTS", 95, False),
        ("lowes", 17, "Lowe's Home Improvement", "LOWES #01822 GARDEN & TOOLS", 86.25, "card", "Home", "MCC-5200", "HOME_IMPROVEMENT_HARDWARE", 85, False),
        ("hotel", 20, "Marriott Bonvoy", "MARRIOTT DOWNTOWN STAY", 268.50, "card", "Travel", "MCC-3509", "TRAVEL_LODGING", 94, False),
        ("uniqlo", 24, "Uniqlo", "UNIQLO USA RETAIL", 94.00, "card", "Shopping", "MCC-5651", "GENERAL_MERCHANDISE_CLOTHING_AND_ACCESSORIES", 82, False),
        ("uber", 28, "Uber Trip", "UBER *TRIP AIRPORT", 46.80, "card", "Travel", "MCC-4121", "TRANSPORTATION_TAXIS_AND_RIDE_SHARES", 76, False),
    ],
}

# Incremental batches returned when the user clicks "Sync Now" (cursor = "v1" -> "v2" -> "v3").
IncrementalRow = tuple[str, str, str, float, str, str, str, str, int, bool]

INCREMENTAL_EVENTS: dict[str, list[IncrementalRow]] = {
    "mock_acc_atlas_checking": [
        ("inc_zelle_1", "Zelle — Sam Dog Walker", "ZELLE PAYMENT TO SAM W.", 45.00, "zelle", "Other", "P2P-ZELLE", "TRANSFER_OUT_ACCOUNT_TRANSFER", 20, False),
        ("inc_venmo_1", "Venmo — Coffee Run", "VENMO PAYMENT 772819201", 18.50, "venmo", "Restaurants", "P2P-VENMO", "TRANSFER_OUT_VENMO", 25, False),
    ],
    "mock_acc_atlas_card": [
        ("inc_tjs_1", "Trader Joe's", "TRADER JOE S #142", 64.30, "card", "Groceries", "MCC-5411", "FOOD_AND_DRINK_GROCERIES", 91, False),
        ("inc_shop_1", "Apple Store", "APPLE.COM/BILL ACCESSORIES", 49.00, "card", "Shopping", "MCC-5732", "GENERAL_MERCHANDISE_ELECTRONICS", 58, False),
    ],
    "mock_acc_meridian_gold": [
        ("inc_din_1", "Sweetgreen", "SQ *SWEETGREEN LUNCH", 21.45, "card", "Restaurants", "MCC-5814", "FOOD_AND_DRINK_FAST_FOOD", 86, False),
        ("inc_groc_1", "Bi-Rite Market", "BI-RITE MARKET GROCERY", 53.80, "card", "Groceries", "MCC-5411", "FOOD_AND_DRINK_GROCERIES", 88, False),
    ],
    "mock_acc_summit_reserve": [
        ("inc_home_1", "Ace Hardware", "ACE HARDWARE #4021", 34.75, "card", "Home", "MCC-5251", "HOME_IMPROVEMENT_HARDWARE", 82, False),
        ("inc_trav_1", "Delta Air Lines", "DELTA AIR 006291823 SEAT UPGRADE", 79.00, "card", "Travel", "MCC-3058", "TRAVEL_FLIGHTS", 94, False),
    ],
}


class MockPlaidProvider(BankSyncProvider):
    """Deterministic fake bank data provider matching Plaid's cursor sync lifecycle."""

    provider_type = "mock"

    def list_available_institutions(self) -> list[ProviderInstitution]:
        return MOCK_CATALOG

    def get_institution(self, provider_institution_id: str) -> ProviderInstitution | None:
        for inst in MOCK_CATALOG:
            if inst.provider_institution_id == provider_institution_id:
                return inst
        return None

    def sync_transactions(
        self,
        provider_institution_id: str,
        selected_account_ids: list[str],
        cursor: str | None,
    ) -> ProviderSyncBatch:
        today = date.today()
        inst = self.get_institution(provider_institution_id)
        if not inst:
            return ProviderSyncBatch(next_cursor=cursor or "v1")

        # Initial backfill: generate 6 months of realistic fake transactions up to today.
        if cursor is None:
            added: list[ProviderTransaction] = []
            balances: dict[str, float] = {}

            for acc in inst.accounts:
                if acc.provider_account_id not in selected_account_ids:
                    continue
                balances[acc.provider_account_id] = acc.current_balance
                templates = ACCOUNT_MONTHLY_TEMPLATES.get(acc.provider_account_id, [])

                for month_offset in range(0, 6):
                    year, month = _months_back(today, month_offset)
                    variance = 1.0 + ((month_offset % 3) - 1) * 0.08

                    for idx, (
                        key,
                        dom,
                        merchant,
                        raw_desc,
                        base_amt,
                        channel,
                        cat,
                        bank_code,
                        bank_label,
                        conf,
                        is_transfer,
                    ) in enumerate(templates):
                        tx_date = _clamp_day(year, month, dom)
                        if tx_date > today:
                            continue
                        if key in ("airline", "hotel") and month_offset % 2 == 1:
                            continue
                        if key == "check_yard" and month_offset % 2 == 1:
                            continue

                        amount = (
                            base_amt
                            if key in ("rent", "gym", "netflix", "payroll_1", "payroll_2", "cc_pay_1", "cc_pay_1_in", "cc_pay_2", "cc_pay_2_in")
                            else round(base_amt * variance, 2)
                        )
                        is_pending = (today - tx_date).days <= 1 and acc.type == "credit"
                        posted_date = None if is_pending else (tx_date + timedelta(days=1)).isoformat()

                        display_merchant = merchant
                        display_raw = raw_desc
                        if key == "check_yard":
                            chk_num = 1046 - month_offset
                            display_merchant = f"Check #{chk_num} — Landscaping"
                            display_raw = f"CHECK #{chk_num} CLEARED"

                        added.append(
                            ProviderTransaction(
                                provider_tx_id=f"{acc.provider_account_id}_{year:04d}{month:02d}_{key}_{idx}",
                                provider_account_id=acc.provider_account_id,
                                date=tx_date.isoformat(),
                                posted_date=posted_date,
                                merchant_name=display_merchant,
                                raw_description=display_raw,
                                amount=amount,
                                payment_channel=channel,
                                suggested_category=cat,
                                bank_category_code=bank_code,
                                bank_category_label=bank_label,
                                initial_confidence=conf,
                                is_pending=is_pending,
                                is_transfer=is_transfer,
                            )
                        )

                if acc.type == "credit":
                    is_atlas = "atlas" in acc.provider_account_id
                    is_meridian = "meridian" in acc.provider_account_id
                    added.append(
                        ProviderTransaction(
                            provider_tx_id=f"{acc.provider_account_id}_pending_latest",
                            provider_account_id=acc.provider_account_id,
                            date=today.isoformat(),
                            posted_date=None,
                            merchant_name="Philz Coffee" if is_atlas else ("Local Bistro" if is_meridian else "Airport Lounge"),
                            raw_description="PENDING AUTH CARD PURCHASE",
                            amount=16.50 if is_atlas else (58.00 if is_meridian else 39.00),
                            payment_channel="card",
                            suggested_category="Restaurants" if (is_atlas or is_meridian) else "Travel",
                            bank_category_code="MCC-5814" if is_atlas else ("MCC-5812" if is_meridian else "MCC-4582"),
                            bank_category_label="FOOD_AND_DRINK_COFFEE" if is_atlas else (
                                "FOOD_AND_DRINK_RESTAURANT" if is_meridian else "TRAVEL_OTHER_TRAVEL"
                            ),
                            initial_confidence=62 if is_atlas else (70 if is_meridian else 55),
                            is_pending=True,
                            is_transfer=False,
                        )
                    )

            return ProviderSyncBatch(
                added=added,
                modified=[],
                removed_ids=[],
                next_cursor="v1",
                updated_balances=balances,
            )

        try:
            step = int(cursor.lstrip("v"))
        except ValueError:
            step = 1

        added_inc: list[ProviderTransaction] = []
        modified_inc: list[ProviderTransaction] = []
        balances_inc: dict[str, float] = {}

        for acc in inst.accounts:
            if acc.provider_account_id not in selected_account_ids:
                continue
            events = INCREMENTAL_EVENTS.get(acc.provider_account_id, [])
            if step - 1 < len(events):
                key, merchant, raw_desc, amt, channel, cat, bank_code, bank_label, conf, is_transfer = events[step - 1]
                added_inc.append(
                    ProviderTransaction(
                        provider_tx_id=f"{acc.provider_account_id}_{key}",
                        provider_account_id=acc.provider_account_id,
                        date=today.isoformat(),
                        posted_date=today.isoformat(),
                        merchant_name=merchant,
                        raw_description=raw_desc,
                        amount=amt,
                        payment_channel=channel,
                        suggested_category=cat,
                        bank_category_code=bank_code,
                        bank_category_label=bank_label,
                        initial_confidence=conf,
                        is_pending=False,
                        is_transfer=is_transfer,
                    )
                )
                balances_inc[acc.provider_account_id] = round(
                    acc.current_balance + (amt if acc.type == "credit" else -amt), 2
                )

            if step == 1 and acc.type == "credit":
                is_atlas = "atlas" in acc.provider_account_id
                is_meridian = "meridian" in acc.provider_account_id
                base_amt = 16.50 if is_atlas else (58.00 if is_meridian else 39.00)
                modified_inc.append(
                    ProviderTransaction(
                        provider_tx_id=f"{acc.provider_account_id}_pending_latest",
                        provider_account_id=acc.provider_account_id,
                        date=today.isoformat(),
                        posted_date=today.isoformat(),
                        merchant_name="Philz Coffee" if is_atlas else ("Local Bistro" if is_meridian else "Airport Lounge"),
                        raw_description="POSTED CARD PURCHASE (INCL. TIP)",
                        amount=round(base_amt + 3.00, 2),
                        payment_channel="card",
                        suggested_category="Restaurants" if (is_atlas or is_meridian) else "Travel",
                        bank_category_code="MCC-5814" if is_atlas else ("MCC-5812" if is_meridian else "MCC-4582"),
                        bank_category_label="FOOD_AND_DRINK_COFFEE" if is_atlas else (
                            "FOOD_AND_DRINK_RESTAURANT" if is_meridian else "TRAVEL_OTHER_TRAVEL"
                        ),
                        initial_confidence=68,
                        is_pending=False,
                        is_transfer=False,
                    )
                )

        return ProviderSyncBatch(
            added=added_inc,
            modified=modified_inc,
            removed_ids=[],
            next_cursor=f"v{step + 1}",
            updated_balances=balances_inc,
        )
