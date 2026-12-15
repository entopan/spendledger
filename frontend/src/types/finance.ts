export type AccountType = 'credit' | 'depository';
export type PeriodKey = 'this_month' | 'last_month' | 'last_3_months' | 'ytd' | 'all';
export type SwipeDirection = 'right' | 'left' | 'down';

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
}

export interface TransactionListResponse {
  items: Transaction[];
  total_count: number;
  total_spend: number;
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
  by_category: CategorySummaryItem[];
  by_account: AccountSummaryItem[];
  monthly_trend: MonthlyTrendItem[];
}
