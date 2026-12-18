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


class ReviewCardOut(BaseModel):
    transaction: TransactionOut
    current_category: CategoryBadge
    next_plausible_category: CategoryBadge | None
    remaining_candidates: int
    same_merchant_count: int = 1


class ReviewQueueResponse(BaseModel):
    items: list[ReviewCardOut]
    total_unverified: int
    can_recover: bool = False
    recoverable_count: int = 0


class SwipeRequest(BaseModel):
    direction: Literal["right", "left", "down"]
    presented_alternative_id: str | None = None


class SwipeResponse(BaseModel):
    transaction: TransactionOut
    direction: Literal["right", "left", "down"]
    assigned_category: CategoryBadge
    confidence: int
    rejected_category_ids: list[str]
    cycle_reset: bool = False
    remaining_unverified: int
    merchant_updated_count: int = 1
    can_recover: bool = True
    recoverable_count: int = 1
    updated_card: ReviewCardOut | None = None


class RecoverSwipeResponse(BaseModel):
    recovered_card: ReviewCardOut | None = None
    restored_count: int
    previous_direction: Literal["right", "left", "down"]
    remaining_unverified: int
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

