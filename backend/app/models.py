from typing import Literal
from pydantic import BaseModel, Field


class UserSummaryOut(BaseModel):
    id: str
    email: str
    display_name: str = ""
    role: Literal["admin", "member"] = "member"


class AuthLoginRequest(BaseModel):
    token: str = ""
    username: str = ""
    password: str = ""


class OtpRequestPayload(BaseModel):
    email: str = Field(min_length=3, max_length=254)


class OtpRequestResponse(BaseModel):
    sent: bool = True
    message: str
    cooldown_seconds: int = 60


class OtpVerifyPayload(BaseModel):
    email: str = Field(min_length=3, max_length=254)
    code: str = Field(min_length=4, max_length=12)


class AuthStatusResponse(BaseModel):
    auth_enabled: bool
    authenticated: bool
    auth_mode: Literal["email_otp", "token", "password"] = "token"
    username_required: bool = False
    misconfigured: bool = False
    message: str = ""
    username: str = ""
    user: UserSummaryOut | None = None
    console_otp_active: bool = False
    idle_timeout_seconds: int = 0
    device_bound: bool = True
    session_proof: str = ""


class AuthTouchResponse(BaseModel):
    ok: bool = True
    idle_timeout_seconds: int = 0


class AdminUserOut(BaseModel):
    id: str
    email: str
    display_name: str = ""
    role: Literal["admin", "member"] = "member"
    is_active: bool = True
    created_at: str
    last_login_at: str | None = None
    institution_count: int = 0
    transaction_count: int = 0


class AdminUserCreate(BaseModel):
    email: str = Field(min_length=3, max_length=254)
    display_name: str = Field(default="", max_length=80)
    role: Literal["admin", "member"] = "member"


class AdminUserUpdate(BaseModel):
    display_name: str | None = Field(default=None, max_length=80)
    role: Literal["admin", "member"] | None = None
    is_active: bool | None = None
    revoke_sessions: bool = False


class AppConfigStatus(BaseModel):
    provider_mode: Literal["mock", "plaid"]
    plaid_configured: bool
    plaid_env: Literal["sandbox", "production"]
    linked_plaid_items: int
    trial_item_limit: int = 10


class MockAccountPreview(BaseModel):
    provider_account_id: str
    name: str
    mask: str
    type: Literal["credit", "depository"]
    subtype: str
    current_balance: float


class AvailableInstitution(BaseModel):
    provider_institution_id: str
    name: str
    tagline: str
    accent_color: str
    already_linked: bool = False
    accounts: list[MockAccountPreview]


class LinkBankRequest(BaseModel):
    provider_institution_id: str
    selected_account_ids: list[str] = Field(min_length=1)


class PlaidLinkTokenRequest(BaseModel):
    institution_id: str | None = None


class PlaidLinkTokenResponse(BaseModel):
    link_token: str
    hosted_link_url: str
    expiration: str | None = None
    mode: Literal["new", "update"] = "new"
    institution_id: str | None = None


class PlaidCompleteRequest(BaseModel):
    link_token: str


class PlaidSandboxQuickLinkRequest(BaseModel):
    institution_id: str = "ins_109508"  # First Platypus Bank (Plaid Sandbox)


class AccountOut(BaseModel):
    id: str
    institution_id: str
    institution_name: str
    provider_account_id: str
    name: str
    mask: str
    type: Literal["credit", "depository"]
    subtype: str
    current_balance: float
    is_active: bool


class InstitutionOut(BaseModel):
    id: str
    provider_institution_id: str
    name: str
    provider_type: str
    status: str
    error_message: str = ""
    last_synced_at: str | None
    accounts: list[AccountOut]


class SyncResult(BaseModel):
    institution_id: str
    institution_name: str
    added: int
    modified: int
    removed: int
    synced_at: str


class LinkBankResponse(BaseModel):
    institution: InstitutionOut
    sync: SyncResult


class PlaidCompleteResponse(BaseModel):
    status: Literal["pending", "exited", "linked", "updated"]
    message: str = ""
    institution: InstitutionOut | None = None
    sync: SyncResult | None = None


class CategoryOut(BaseModel):
    id: str
    name: str
    color: str
    sort_order: int
    transaction_count: int = 0
    total_spend: float = 0.0


class CategoryCreate(BaseModel):
    name: str = Field(min_length=1, max_length=40)
    color: str = Field(default="#0F766E", pattern=r"^#[0-9A-Fa-f]{6}$")


class CategoryUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=40)
    color: str | None = Field(default=None, pattern=r"^#[0-9A-Fa-f]{6}$")


class CategoryBadge(BaseModel):
    id: str
    name: str
    color: str


class TransferPartnerSummary(BaseModel):
    id: str
    date: str
    merchant_name: str
    amount: float
    account_name: str
    account_mask: str
    institution_name: str


class TransferCandidateOut(TransferPartnerSummary):
    exact_amount_match: bool = False
    days_apart: int = 0


class PairTransferRequest(BaseModel):
    partner_tx_id: str = Field(min_length=1, max_length=80)


class ReconcileTransfersResponse(BaseModel):
    cross_account_pairs: int
    same_card_offset_pairs: int
    same_account_offset_pairs: int
    total_pairs: int
    cleared: int


class TransactionOut(BaseModel):
    id: str
    account_id: str
    account_name: str
    account_mask: str
    account_type: Literal["credit", "depository"]
    institution_name: str
    date: str
    posted_date: str | None
    merchant_name: str
    raw_description: str
    amount: float
    payment_channel: str
    bank_category_code: str
    bank_category_label: str
    category_id: str
    category_name: str
    category_color: str
    category_confidence: int
    rejected_category_ids: list[str]
    user_note: str
    is_pending: bool
    is_transfer: bool
    transfer_pair_id: str | None = None
    transfer_match_type: str = ""
    transfer_locked: bool = False
    transfer_partner: TransferPartnerSummary | None = None
    is_income: bool = False
    income_source: str = ""
    income_source_label: str = ""
    income_locked: bool = False
    updated_same_merchant_count: int = 0


class SameMerchantCountOut(BaseModel):
    merchant_name: str
    other_expense_count: int
    other_unconfirmed_or_different_count: int = 0


class TransactionUpdate(BaseModel):
    category_id: str | None = None
    apply_category_to_same_merchant: bool = False
    user_note: str | None = Field(default=None, max_length=240)
    is_transfer: bool | None = None
    is_income: bool | None = None
    income_source: str | None = Field(default=None, max_length=40)
    merchant_name: str | None = Field(default=None, min_length=1, max_length=80)


class TransactionListResponse(BaseModel):
    items: list[TransactionOut]
    total_count: int
    total_spend: float
    total_income: float = 0.0
    has_more: bool = False
    next_offset: int | None = None


SwipeDatePreset = Literal["all", "this_month", "last_30_days", "last_90_days", "ytd", "custom"]
SwipeSortBy = Literal["confidence", "date_desc", "amount_desc"]


class ReviewPreferencesOut(BaseModel):
    swipe_date_preset: SwipeDatePreset = "all"
    swipe_start_date: str | None = None
    swipe_end_date: str | None = None
    swipe_max_confidence: int = Field(default=99, ge=0, le=99)
    swipe_sort_by: SwipeSortBy = "confidence"
    swipe_hide_pending: bool = False


class ReviewPreferencesUpdate(BaseModel):
    swipe_date_preset: SwipeDatePreset | None = None
    swipe_start_date: str | None = None
    swipe_end_date: str | None = None
    swipe_max_confidence: int | None = Field(default=None, ge=0, le=99)
    swipe_sort_by: SwipeSortBy | None = None
    swipe_hide_pending: bool | None = None


class ReviewCardOut(BaseModel):
    transaction: TransactionOut
    current_category: CategoryBadge
    next_plausible_category: CategoryBadge | None
    remaining_candidates: int
    same_merchant_count: int = 1
    same_merchant_label: str = ""
    default_apply_same_merchant: bool = True
    rejected_categories: list[CategoryBadge] = Field(default_factory=list)


class ReviewQueueResponse(BaseModel):
    items: list[ReviewCardOut]
    total_unverified: int
    badge_unverified: int = 0
    skipped_in_filter: int = 0
    can_recover: bool = False
    recoverable_count: int = 0


SwipeDirection = Literal["right", "left", "down", "income"]


class SwipeRequest(BaseModel):
    direction: SwipeDirection
    presented_alternative_id: str | None = None
    apply_to_same_merchant: bool = True
    max_confidence: int = Field(default=99, ge=0, le=99)
    start_date: str | None = None
    end_date: str | None = None
    account_id: str | None = None
    hide_pending: bool = False
    exclude_ids: list[str] = Field(default_factory=list)


class SwipeResponse(BaseModel):
    transaction: TransactionOut
    direction: SwipeDirection
    assigned_category: CategoryBadge
    confidence: int
    rejected_category_ids: list[str]
    cycle_reset: bool = False
    remaining_unverified: int
    badge_unverified: int = 0
    merchant_updated_count: int = 1
    affected_tx_ids: list[str] = Field(default_factory=list)
    applied_to_same_merchant: bool = True
    can_recover: bool = True
    recoverable_count: int = 1
    updated_card: ReviewCardOut | None = None


class RecoverSwipeResponse(BaseModel):
    recovered_card: ReviewCardOut | None = None
    matches_active_filter: bool = True
    restored_count: int
    previous_direction: SwipeDirection
    remaining_unverified: int
    badge_unverified: int = 0
    can_recover: bool
    recoverable_count: int


class CategorySummaryItem(BaseModel):
    category_id: str
    category_name: str
    color: str
    total: float
    percentage: float
    transaction_count: int


class IncomeSourceSummaryItem(BaseModel):
    source: str
    label: str
    color: str
    total: float
    percentage: float
    transaction_count: int


class AccountSummaryItem(BaseModel):
    account_id: str
    account_name: str
    account_mask: str
    account_type: Literal["credit", "depository"]
    institution_name: str
    total: float
    percentage: float
    transaction_count: int


class MonthlyTrendItem(BaseModel):
    month: str          # YYYY-MM
    label: str          # e.g. "Dec"
    total: float
    credit_total: float
    checking_total: float
    income_total: float = 0.0


class SummaryResponse(BaseModel):
    period: str
    start_date: str
    end_date: str
    total_spend: float
    previous_period_spend: float
    delta_percent: float | None
    credit_card_spend: float
    checking_spend: float
    transaction_count: int
    linked_account_count: int
    total_income: float = 0.0
    previous_period_income: float = 0.0
    income_delta_percent: float | None = None
    income_count: int = 0
    net_cash_flow: float = 0.0
    savings_rate: float | None = None
    by_category: list[CategorySummaryItem]
    by_income_source: list[IncomeSourceSummaryItem] = Field(default_factory=list)
    by_account: list[AccountSummaryItem]
    monthly_trend: list[MonthlyTrendItem]


RecurringCadence = Literal["weekly", "biweekly", "monthly", "quarterly", "annual"]
RecurringKind = Literal["subscription", "utility", "housing", "membership", "recurring"]
RecurringStatus = Literal["active", "possibly_ended", "dismissed"]


class RecurringChargePoint(BaseModel):
    id: str
    date: str
    amount: float
    account_name: str
    account_mask: str


class RecurringItemOut(BaseModel):
    merchant_key: str
    merchant_name: str
    kind: RecurringKind
    cadence: RecurringCadence
    cadence_label: str
    status: RecurringStatus
    is_variable: bool = False
    latest_amount: float
    previous_amount: float | None = None
    average_amount: float
    monthly_cost: float
    annual_cost: float
    price_increased: bool = False
    price_decreased: bool = False
    price_delta: float | None = None
    price_delta_percent: float | None = None
    last_charged_date: str
    next_expected_date: str
    days_until_next: int
    charge_count: int
    category_id: str
    category_name: str
    category_color: str
    account_id: str
    account_name: str
    account_mask: str
    institution_name: str
    recent_charges: list[RecurringChargePoint]


class RecurringSummaryResponse(BaseModel):
    monthly_total: float
    annual_total: float
    active_count: int
    price_increase_count: int
    upcoming_30d_total: float
    upcoming_count: int
    items: list[RecurringItemOut]
    inactive_items: list[RecurringItemOut]
    dismissed_items: list[RecurringItemOut]


class RecurringOverrideRequest(BaseModel):
    merchant_key: str = Field(min_length=1, max_length=160)
    status: Literal["active", "dismissed", "auto"]


# ---------- Credit Card Perks & Statement Credits ----------

PerkCadence = Literal[
    "monthly",
    "quarterly",
    "semiannual",
    "annual_calendar",
    "annual_anniversary",
    "multi_year",
]
PerkTrackingMode = Literal["hybrid", "manual"]
PerkMatchSign = Literal["credit", "charge", "any"]
PerkStatus = Literal["available", "partial", "used"]
PerkUsageSource = Literal["auto", "manual", "none"]
PerkCycleType = Literal["calendar", "anniversary", "multi_year"]
PerkPeriodSegmentStatus = Literal["used", "partial", "available", "missed", "future"]


class PerkTemplateItemOut(BaseModel):
    name: str
    description: str
    amount: float
    december_bonus_amount: float = 0.0
    cadence: PerkCadence
    cadence_label: str
    multi_year_interval: int = 4
    tracking_mode: PerkTrackingMode = "hybrid"
    match_keywords: list[str] = Field(default_factory=list)
    match_sign: PerkMatchSign = "credit"
    annual_value: float


class CardPerkTemplateOut(BaseModel):
    template_id: str
    card_name: str
    issuer: str
    annual_fee: float
    card_color: str
    tagline: str
    total_annual_perk_value: float
    perks: list[PerkTemplateItemOut]


class PerkMatchedTransactionOut(BaseModel):
    id: str
    date: str
    merchant_name: str
    amount: float
    credited_value: float
    is_paired_offset: bool = False


class PerkCyclePeriodOut(BaseModel):
    period_key: str
    short_label: str
    period_label: str
    allowance: float
    used_amount: float
    status: PerkPeriodSegmentStatus
    is_current: bool = False
    is_future: bool = False


class CardPerkOut(BaseModel):
    id: str
    profile_id: str
    card_name: str
    account_id: str | None = None
    name: str
    description: str
    amount: float
    december_bonus_amount: float = 0.0
    cadence: PerkCadence
    cadence_label: str
    multi_year_interval: int = 4
    tracking_mode: PerkTrackingMode
    match_keywords: list[str]
    match_sign: PerkMatchSign
    is_active: bool
    sort_order: int
    # Current period computed state
    period_key: str
    period_label: str
    period_start: str
    period_end: str
    days_remaining: int
    allowance: float
    auto_matched_amount: float
    manual_amount: float | None = None
    is_marked_used: bool = False
    manual_note: str = ""
    used_amount: float
    remaining_amount: float
    usage_percent: float
    usage_source: PerkUsageSource
    status: PerkStatus
    is_expiring_soon: bool
    matched_transactions: list[PerkMatchedTransactionOut]
    # Full current-year / membership-year aggregates for ROI & whole-cycle tracking
    ytd_redeemed: float
    annual_potential: float
    cycle_type: PerkCycleType = "calendar"
    cycle_label: str = ""
    cycle_used: float = 0.0
    cycle_total: float = 0.0
    cycle_percent: float = 0.0
    cycle_periods: list[PerkCyclePeriodOut] = Field(default_factory=list)


class CardPerkProfileOut(BaseModel):
    id: str
    account_id: str | None = None
    account_name: str | None = None
    account_mask: str | None = None
    institution_name: str | None = None
    template_id: str
    card_name: str
    issuer: str
    annual_fee: float
    renewal_month: int
    renewal_day: int
    card_color: str
    cycle_summary: str = ""
    active_perk_count: int
    used_perk_count: int
    expiring_soon_count: int
    current_cycle_available: float
    ytd_redeemed: float
    annual_potential: float
    period_potential: float = 0.0
    net_value: float
    fee_offset_percent: float | None = None
    perks: list[CardPerkOut]


PerkPeriodMode = Literal["ytd", "year", "custom"]


class PerksDashboardResponse(BaseModel):
    as_of_date: str
    period_mode: PerkPeriodMode = "ytd"
    start_date: str = ""
    end_date: str = ""
    is_historical: bool = False
    available_years: list[int] = Field(default_factory=list)
    total_annual_fees: float
    total_ytd_redeemed: float
    total_annual_potential: float
    total_period_potential: float = 0.0
    total_net_value: float
    overall_fee_offset_percent: float | None = None
    total_available_now: float
    expiring_soon_count: int
    expiring_soon_value: float
    expiring_perks: list[CardPerkOut]
    cards: list[CardPerkProfileOut]


class CreateCardPerkProfileRequest(BaseModel):
    template_id: str = Field(default="custom", max_length=60)
    card_name: str | None = Field(default=None, min_length=1, max_length=80)
    issuer: str | None = Field(default=None, max_length=60)
    account_id: str | None = None
    annual_fee: float | None = Field(default=None, ge=0, le=10000)
    renewal_month: int = Field(default=1, ge=1, le=12)
    renewal_day: int = Field(default=1, ge=1, le=31)
    card_color: str | None = Field(default=None, max_length=20)


class UpdateCardPerkProfileRequest(BaseModel):
    card_name: str | None = Field(default=None, min_length=1, max_length=80)
    issuer: str | None = Field(default=None, max_length=60)
    account_id: str | None = None
    clear_account: bool = False
    annual_fee: float | None = Field(default=None, ge=0, le=10000)
    renewal_month: int | None = Field(default=None, ge=1, le=12)
    renewal_day: int | None = Field(default=None, ge=1, le=31)
    card_color: str | None = Field(default=None, max_length=20)


class CreateCardPerkRequest(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    description: str = Field(default="", max_length=240)
    amount: float = Field(gt=0, le=50000)
    december_bonus_amount: float = Field(default=0.0, ge=0, le=5000)
    cadence: PerkCadence = "monthly"
    multi_year_interval: int = Field(default=4, ge=2, le=10)
    tracking_mode: PerkTrackingMode = "hybrid"
    match_keywords: list[str] = Field(default_factory=list)
    match_sign: PerkMatchSign = "credit"


class UpdateCardPerkRequest(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=80)
    description: str | None = Field(default=None, max_length=240)
    amount: float | None = Field(default=None, gt=0, le=50000)
    december_bonus_amount: float | None = Field(default=None, ge=0, le=5000)
    cadence: PerkCadence | None = None
    multi_year_interval: int | None = Field(default=None, ge=2, le=10)
    tracking_mode: PerkTrackingMode | None = None
    match_keywords: list[str] | None = None
    match_sign: PerkMatchSign | None = None
    is_active: bool | None = None


class SetPerkUsageRequest(BaseModel):
    period_key: str | None = Field(default=None, max_length=40)
    is_marked_used: bool | None = None
    manual_amount: float | None = Field(default=None, ge=0, le=50000)
    note: str | None = Field(default=None, max_length=240)
    clear_override: bool = False


