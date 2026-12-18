export type AccountType = 'credit' | 'depository';
export type PeriodKey = 'this_month' | 'last_month' | 'last_3_months' | 'ytd' | 'all';
export type SwipeDirection = 'right' | 'left' | 'down';
export type TransactionViewType = 'expenses' | 'income' | 'all';
export type TransactionSortBy = 'date' | 'amount';
export type TransactionSortDir = 'desc' | 'asc';
export type IncomeSourceSlug =
  | 'salary'
  | 'bonus'
  | 'interest'
  | 'side_income'
  | 'reimbursement'
  | 'other_income';

export const INCOME_SOURCE_OPTIONS: {
  slug: IncomeSourceSlug;
  label: string;
  color: string;
}[] = [
  { slug: 'salary', label: 'Salary / Payroll', color: '#34C759' },
  { slug: 'bonus', label: 'Bonus', color: '#30B0C7' },
  { slug: 'interest', label: 'Interest & Dividends', color: '#007AFF' },
  { slug: 'side_income', label: 'Side Income', color: '#AF52DE' },
  { slug: 'reimbursement', label: 'Reimbursement', color: '#FF9500' },
  { slug: 'other_income', label: 'Other Income', color: '#5AC8FA' },
];

export interface AuthUser {
  id: string;
  email: string;
  display_name: string;
  role: 'admin' | 'member';
}

export interface AuthStatus {
  auth_enabled: boolean;
  authenticated: boolean;
  auth_mode: 'email_otp' | 'token' | 'password';
  username_required: boolean;
  misconfigured: boolean;
  message: string;
  username: string;
  user: AuthUser | null;
  console_otp_active?: boolean;
}

export interface OtpRequestResponse {
  sent: boolean;
  message: string;
  cooldown_seconds: number;
}

export interface AdminUser {
  id: string;
  email: string;
  display_name: string;
  role: 'admin' | 'member';
  is_active: boolean;
  created_at: string;
  last_login_at: string | null;
  institution_count: number;
  transaction_count: number;
}

export interface AppConfigStatus {
  provider_mode: 'mock' | 'plaid';
  plaid_configured: boolean;
  plaid_env: 'sandbox' | 'production';
  linked_plaid_items: number;
  trial_item_limit: number;
}

export interface MockAccountPreview {
  provider_account_id: string;
  name: string;
  mask: string;
  type: AccountType;
  subtype: string;
  current_balance: number;
}

export interface AvailableInstitution {
  provider_institution_id: string;
  name: string;
  tagline: string;
  accent_color: string;
  already_linked: boolean;
  accounts: MockAccountPreview[];
}

export interface Account {
  id: string;
  institution_id: string;
  institution_name: string;
  provider_account_id: string;
  name: string;
  mask: string;
  type: AccountType;
  subtype: string;
  current_balance: number;
  is_active: boolean;
}

export interface Institution {
  id: string;
  provider_institution_id: string;
  name: string;
  provider_type: string;
  status: string;
  error_message: string;
  last_synced_at: string | null;
  accounts: Account[];
}

export interface SyncResult {
  institution_id: string;
  institution_name: string;
  added: number;
  modified: number;
  removed: number;
  synced_at: string;
}

export interface LinkBankResponse {
  institution: Institution;
  sync: SyncResult;
}

export interface PlaidLinkTokenResponse {
  link_token: string;
  hosted_link_url: string;
  expiration?: string | null;
  mode: 'new' | 'update';
  institution_id?: string | null;
}

export interface PlaidCompleteResponse {
  status: 'pending' | 'exited' | 'linked' | 'updated';
  message: string;
  institution: Institution | null;
  sync: SyncResult | null;
}

export interface Category {
  id: string;
  name: string;
  color: string;
  sort_order: number;
  transaction_count: number;
  total_spend: number;
}

export interface CategoryBadge {
  id: string;
  name: string;
  color: string;
}

export type TransferMatchType =
  | 'cross_account'
  | 'same_card_offset'
  | 'same_account_offset'
  | 'manual'
  | '';

export interface TransferPartnerSummary {
  id: string;
  date: string;
  merchant_name: string;
  amount: number;
  account_name: string;
  account_mask: string;
  institution_name: string;
}

export interface TransferCandidate extends TransferPartnerSummary {
  exact_amount_match: boolean;
  days_apart: number;
}

export interface ReconcileTransfersResult {
  cross_account_pairs: number;
  same_card_offset_pairs: number;
  same_account_offset_pairs: number;
  total_pairs: number;
  cleared: number;
}

export interface Transaction {
  id: string;
  account_id: string;
  account_name: string;
  account_mask: string;
  account_type: AccountType;
  institution_name: string;
  date: string;
  posted_date: string | null;
  merchant_name: string;
  raw_description: string;
  amount: number;
  payment_channel: string;
  bank_category_code: string;
  bank_category_label: string;
  category_id: string;
  category_name: string;
  category_color: string;
  category_confidence: number;
  rejected_category_ids: string[];
  user_note: string;
  is_pending: boolean;
  is_transfer: boolean;
  transfer_pair_id?: string | null;
  transfer_match_type?: TransferMatchType;
  transfer_locked?: boolean;
  transfer_partner?: TransferPartnerSummary | null;
  is_income?: boolean;
  income_source?: string;
  income_source_label?: string;
  income_locked?: boolean;
  updated_same_merchant_count?: number;
}

export interface SameMerchantCount {
  merchant_name: string;
  other_expense_count: number;
  other_unconfirmed_or_different_count?: number;
}

export interface TransactionListResponse {
  items: Transaction[];
  total_count: number;
  total_spend: number;
  total_income?: number;
  has_more: boolean;
  next_offset: number | null;
}

export interface ReviewCard {
  transaction: Transaction;
  current_category: CategoryBadge;
  next_plausible_category: CategoryBadge | null;
  remaining_candidates: number;
  same_merchant_count: number;
}

export interface ReviewQueueResponse {
  items: ReviewCard[];
  total_unverified: number;
  can_recover: boolean;
  recoverable_count: number;
}

export interface SwipeResponse {
  transaction: Transaction;
  direction: SwipeDirection;
  assigned_category: CategoryBadge;
  confidence: number;
  rejected_category_ids: string[];
  cycle_reset: boolean;
  remaining_unverified: number;
  merchant_updated_count: number;
  can_recover: boolean;
  recoverable_count: number;
  updated_card?: ReviewCard | null;
}

export interface RecoverSwipeResponse {
  recovered_card: ReviewCard | null;
  restored_count: number;
  previous_direction: SwipeDirection;
  remaining_unverified: number;
  can_recover: boolean;
  recoverable_count: number;
}

export interface CategorySummaryItem {
  category_id: string;
  category_name: string;
  color: string;
  total: number;
  percentage: number;
  transaction_count: number;
}

export interface IncomeSourceSummaryItem {
  source: string;
  label: string;
  color: string;
  total: number;
  percentage: number;
  transaction_count: number;
}

export interface AccountSummaryItem {
  account_id: string;
  account_name: string;
  account_mask: string;
  account_type: AccountType;
  institution_name: string;
  total: number;
  percentage: number;
  transaction_count: number;
}

export interface MonthlyTrendItem {
  month: string;
  label: string;
  total: number;
  credit_total: number;
  checking_total: number;
  income_total?: number;
}

export interface SummaryResponse {
  period: PeriodKey;
  start_date: string;
  end_date: string;
  total_spend: number;
  previous_period_spend: number;
  delta_percent: number | null;
  credit_card_spend: number;
  checking_spend: number;
  transaction_count: number;
  linked_account_count: number;
  total_income: number;
  previous_period_income: number;
  income_delta_percent: number | null;
  income_count: number;
  net_cash_flow: number;
  savings_rate: number | null;
  by_category: CategorySummaryItem[];
  by_income_source: IncomeSourceSummaryItem[];
  by_account: AccountSummaryItem[];
  monthly_trend: MonthlyTrendItem[];
}

export type RecurringCadence = 'weekly' | 'biweekly' | 'monthly' | 'quarterly' | 'annual';
export type RecurringKind = 'subscription' | 'utility' | 'housing' | 'membership' | 'recurring';
export type RecurringStatus = 'active' | 'possibly_ended' | 'dismissed';

export interface RecurringChargePoint {
  id: string;
  date: string;
  amount: number;
  account_name: string;
  account_mask: string;
}

export interface RecurringItem {
  merchant_key: string;
  merchant_name: string;
  kind: RecurringKind;
  cadence: RecurringCadence;
  cadence_label: string;
  status: RecurringStatus;
  is_variable: boolean;
  latest_amount: number;
  previous_amount: number | null;
  average_amount: number;
  monthly_cost: number;
  annual_cost: number;
  price_increased: boolean;
  price_decreased: boolean;
  price_delta: number | null;
  price_delta_percent: number | null;
  last_charged_date: string;
  next_expected_date: string;
  days_until_next: number;
  charge_count: number;
  category_id: string;
  category_name: string;
  category_color: string;
  account_id: string;
  account_name: string;
  account_mask: string;
  institution_name: string;
  recent_charges: RecurringChargePoint[];
}

export interface RecurringSummaryResponse {
  monthly_total: number;
  annual_total: number;
  active_count: number;
  price_increase_count: number;
  upcoming_30d_total: number;
  upcoming_count: number;
  items: RecurringItem[];
  inactive_items: RecurringItem[];
  dismissed_items: RecurringItem[];
}

