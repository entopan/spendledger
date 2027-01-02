import type {
  AccountType,
  AdminUser,
  AppConfigStatus,
  AuthStatus,
  AvailableInstitution,
  CardPerkTemplate,
  Category,
  Institution,
  LinkBankResponse,
  OtpRequestResponse,
  PerkCadence,
  PerkMatchSign,
  PerksDashboardResponse,
  PerksQueryParams,
  PerkTrackingMode,
  PeriodKey,
  PlaidCompleteResponse,
  PlaidLinkTokenResponse,
  ReconcileTransfersResult,
  RecoverSwipeResponse,
  RecurringSummaryResponse,
  ReviewPreferences,
  ReviewQueueParams,
  ReviewQueueResponse,
  SameMerchantCount,
  SummaryResponse,
  SwipeDirection,
  SwipeResponse,
  SyncResult,
  Transaction,
  TransactionListResponse,
  TransactionSortBy,
  TransactionSortDir,
  TransactionViewType,
  TransferCandidate,
} from '../types/finance';
import {
  clearSessionProof,
  getOrCreateDeviceId,
  getSessionProof,
  setSessionProof,
} from '../utils/deviceSession';

export const UNAUTHORIZED_EVENT = 'spendledger:unauthorized';
export const API_ACTIVITY_EVENT = 'spendledger:api-activity';

interface ApiRequestInit extends RequestInit {
  background?: boolean;
}

async function request<T>(url: string, init?: ApiRequestInit): Promise<T> {
  const { background, headers: initHeaders, ...restInit } = init ?? {};
  const mergedHeaders: Record<string, string> = {
    'Content-Type': 'application/json',
    'X-SpendLedger-Device-Id': getOrCreateDeviceId(),
    ...((initHeaders as Record<string, string> | undefined) ?? {}),
  };
  const sessionProof = getSessionProof();
  if (sessionProof) {
    mergedHeaders['X-SpendLedger-Session-Proof'] = sessionProof;
  }
  if (background) {
    mergedHeaders['X-SpendLedger-Background'] = '1';
  }

  const res = await fetch(url, {
    credentials: 'same-origin',
    headers: mergedHeaders,
    ...restInit,
  });

  if (!res.ok) {
    let detail = `Request failed (${res.status})`;
    try {
      const body = await res.json();
      if (body?.detail) detail = String(body.detail);
    } catch {
      // keep default message
    }
    if (res.status === 401 && (!url.startsWith('/api/auth/') || url === '/api/auth/touch')) {
      clearSessionProof();
      window.dispatchEvent(new CustomEvent(UNAUTHORIZED_EVENT, { detail }));
    }
    throw new Error(detail);
  }

  if (
    !background &&
    url !== '/api/auth/status' &&
    url !== '/api/auth/logout' &&
    url !== '/api/auth/request-code'
  ) {
    window.dispatchEvent(new Event(API_ACTIVITY_EVENT));
  }

  if (res.status === 204) {
    return undefined as T;
  }
  return res.json() as Promise<T>;
}

async function captureAuthSession(promise: Promise<AuthStatus>): Promise<AuthStatus> {
  const status = await promise;
  if (status.authenticated && status.session_proof) {
    setSessionProof(status.session_proof);
  } else if (!status.authenticated) {
    clearSessionProof();
  }
  return status;
}

export const api = {
  getAuthStatus: () => request<AuthStatus>('/api/auth/status'),

  touchSession: () =>
    request<{ ok: boolean; idle_timeout_seconds: number }>('/api/auth/touch', {
      method: 'POST',
    }),

  requestLoginCode: (email: string) =>
    request<OtpRequestResponse>('/api/auth/request-code', {
      method: 'POST',
      body: JSON.stringify({ email }),
    }),

  verifyLoginCode: (email: string, code: string) =>
    captureAuthSession(
      request<AuthStatus>('/api/auth/verify-code', {
        method: 'POST',
        body: JSON.stringify({ email, code }),
      })
    ),

  loginWithToken: (token: string) =>
    captureAuthSession(
      request<AuthStatus>('/api/auth/login', {
        method: 'POST',
        body: JSON.stringify({ token }),
      })
    ),

  login: (username: string, password: string) =>
    captureAuthSession(
      request<AuthStatus>('/api/auth/login', {
        method: 'POST',
        body: JSON.stringify({ username, password }),
      })
    ),

  logout: async () => {
    try {
      return await request<AuthStatus>('/api/auth/logout', {
        method: 'POST',
      });
    } finally {
      clearSessionProof();
    }
  },

  // --- Admin Users ---
  getAdminUsers: () => request<AdminUser[]>('/api/admin/users'),

  createAdminUser: (payload: {
    email: string;
    display_name?: string;
    role?: 'admin' | 'member';
  }) =>
    request<AdminUser>('/api/admin/users', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  updateAdminUser: (
    userId: string,
    payload: {
      display_name?: string;
      role?: 'admin' | 'member';
      is_active?: boolean;
      revoke_sessions?: boolean;
    }
  ) =>
    request<AdminUser>(`/api/admin/users/${userId}`, {
      method: 'PATCH',
      body: JSON.stringify(payload),
    }),

  deleteAdminUser: (userId: string) =>
    request<void>(`/api/admin/users/${userId}`, { method: 'DELETE' }),

  getConfigStatus: () => request<AppConfigStatus>('/api/config/status'),

  getProviderInstitutions: () =>
    request<AvailableInstitution[]>('/api/providers/institutions'),

  getAccounts: () => request<Institution[]>('/api/accounts'),

  linkBank: (provider_institution_id: string, selected_account_ids: string[]) =>
    request<LinkBankResponse>('/api/accounts/link', {
      method: 'POST',
      body: JSON.stringify({ provider_institution_id, selected_account_ids }),
    }),

  // --- Plaid Hosted Link ---
  getPendingPlaidSession: () =>
    request<PlaidLinkTokenResponse | null>('/api/plaid/pending-session'),

  createPlaidLinkToken: (institutionId?: string) =>
    request<PlaidLinkTokenResponse>('/api/plaid/link-token', {
      method: 'POST',
      body: JSON.stringify(institutionId ? { institution_id: institutionId } : {}),
    }),

  completePlaidLink: (link_token: string, background = false) =>
    request<PlaidCompleteResponse>('/api/plaid/complete', {
      method: 'POST',
      body: JSON.stringify({ link_token }),
      background,
    }),

  sandboxQuickLink: (institution_id = 'ins_109508') =>
    request<LinkBankResponse>('/api/plaid/sandbox-quick-link', {
      method: 'POST',
      body: JSON.stringify({ institution_id }),
    }),

  syncInstitution: (institutionId: string) =>
    request<SyncResult>(`/api/accounts/${institutionId}/sync`, { method: 'POST' }),

  syncAll: (background = false) =>
    request<SyncResult[]>('/api/sync', { method: 'POST', background }),

  unlinkInstitution: (institutionId: string) =>
    request<void>(`/api/accounts/${institutionId}`, { method: 'DELETE' }),

  getSummary: (
    period: PeriodKey,
    accountType?: AccountType,
    customRange?: { startDate?: string; endDate?: string }
  ) => {
    const params = new URLSearchParams({ period });
    if (accountType) params.set('account_type', accountType);
    if (period === 'custom') {
      if (customRange?.startDate) params.set('start_date', customRange.startDate);
      if (customRange?.endDate) params.set('end_date', customRange.endDate);
    }
    return request<SummaryResponse>(`/api/summary?${params.toString()}`);
  },

  getTransactions: (filters: {
    tx_type?: TransactionViewType;
    income_source?: string;
    account_type?: AccountType;
    account_id?: string;
    category_id?: string;
    payment_channel?: string;
    search?: string;
    include_transfers?: boolean;
    start_date?: string;
    end_date?: string;
    sort_by?: TransactionSortBy;
    sort_dir?: TransactionSortDir;
    limit?: number;
    offset?: number;
  }) => {
    const params = new URLSearchParams();
    if (filters.tx_type) params.set('tx_type', filters.tx_type);
    if (filters.income_source) params.set('income_source', filters.income_source);
    if (filters.account_type) params.set('account_type', filters.account_type);
    if (filters.account_id) params.set('account_id', filters.account_id);
    if (filters.category_id) params.set('category_id', filters.category_id);
    if (filters.payment_channel) params.set('payment_channel', filters.payment_channel);
    if (filters.search) params.set('search', filters.search);
    if (filters.include_transfers) params.set('include_transfers', 'true');
    if (filters.start_date) params.set('start_date', filters.start_date);
    if (filters.end_date) params.set('end_date', filters.end_date);
    if (filters.sort_by) params.set('sort_by', filters.sort_by);
    if (filters.sort_dir) params.set('sort_dir', filters.sort_dir);
    if (filters.limit !== undefined) params.set('limit', String(filters.limit));
    if (filters.offset !== undefined) params.set('offset', String(filters.offset));
    return request<TransactionListResponse>(`/api/transactions?${params.toString()}`);
  },

  getReviewPreferences: () =>
    request<ReviewPreferences>('/api/transactions/review-preferences'),

  updateReviewPreferences: (payload: Partial<ReviewPreferences>) =>
    request<ReviewPreferences>('/api/transactions/review-preferences', {
      method: 'PUT',
      body: JSON.stringify(payload),
    }),

  getReviewQueue: (filters: ReviewQueueParams = {}) => {
    const params = new URLSearchParams();
    params.set('max_confidence', String(filters.max_confidence ?? 99));
    params.set('limit', String(filters.limit ?? 30));
    if (filters.start_date) params.set('start_date', filters.start_date);
    if (filters.end_date) params.set('end_date', filters.end_date);
    if (filters.sort_by) params.set('sort_by', filters.sort_by);
    if (filters.account_id) params.set('account_id', filters.account_id);
    if (filters.hide_pending) params.set('hide_pending', 'true');
    if (filters.exclude_ids && filters.exclude_ids.length > 0) {
      params.set('exclude_ids', filters.exclude_ids.join(','));
    }
    return request<ReviewQueueResponse>(
      `/api/transactions/review-queue?${params.toString()}`
    );
  },

  swipeTransaction: (
    txId: string,
    payload: {
      direction: SwipeDirection;
      presented_alternative_id?: string | null;
      apply_to_same_merchant?: boolean;
      max_confidence?: number;
      start_date?: string | null;
      end_date?: string | null;
      account_id?: string | null;
      hide_pending?: boolean;
      exclude_ids?: string[];
    }
  ) =>
    request<SwipeResponse>(`/api/transactions/${txId}/swipe`, {
      method: 'POST',
      body: JSON.stringify({
        direction: payload.direction,
        presented_alternative_id: payload.presented_alternative_id ?? null,
        apply_to_same_merchant: payload.apply_to_same_merchant ?? true,
        max_confidence: payload.max_confidence ?? 99,
        start_date: payload.start_date || null,
        end_date: payload.end_date || null,
        account_id: payload.account_id || null,
        hide_pending: payload.hide_pending ?? false,
        exclude_ids: payload.exclude_ids ?? [],
      }),
    }),

  recoverLastSwipe: (filters: Omit<ReviewQueueParams, 'limit' | 'sort_by'> = {}) => {
    const params = new URLSearchParams();
    if (filters.max_confidence !== undefined) {
      params.set('max_confidence', String(filters.max_confidence));
    }
    if (filters.start_date) params.set('start_date', filters.start_date);
    if (filters.end_date) params.set('end_date', filters.end_date);
    if (filters.account_id) params.set('account_id', filters.account_id);
    if (filters.hide_pending) params.set('hide_pending', 'true');
    if (filters.exclude_ids && filters.exclude_ids.length > 0) {
      params.set('exclude_ids', filters.exclude_ids.join(','));
    }
    const qs = params.toString();
    return request<RecoverSwipeResponse>(
      `/api/transactions/swipe/recover${qs ? `?${qs}` : ''}`,
      { method: 'POST' }
    );
  },

  updateTransaction: (
    txId: string,
    payload: {
      category_id?: string;
      apply_category_to_same_merchant?: boolean;
      user_note?: string;
      is_transfer?: boolean;
      is_income?: boolean;
      income_source?: string;
      merchant_name?: string;
    }
  ) =>
    request<Transaction>(`/api/transactions/${txId}`, {
      method: 'PATCH',
      body: JSON.stringify(payload),
    }),

  getSameMerchantCount: (txId: string) =>
    request<SameMerchantCount>(`/api/transactions/${txId}/same-merchant-count`),

  getPairCandidates: (txId: string, limit = 15) =>
    request<TransferCandidate[]>(
      `/api/transactions/${txId}/pair-candidates?limit=${limit}`
    ),

  pairTransaction: (txId: string, partner_tx_id: string) =>
    request<Transaction>(`/api/transactions/${txId}/pair`, {
      method: 'POST',
      body: JSON.stringify({ partner_tx_id }),
    }),

  unpairTransaction: (txId: string) =>
    request<Transaction>(`/api/transactions/${txId}/unpair`, {
      method: 'POST',
    }),

  reconcileTransfers: () =>
    request<ReconcileTransfersResult>('/api/transactions/reconcile-transfers', {
      method: 'POST',
    }),

  getCategories: () => request<Category[]>('/api/categories'),

  createCategory: (name: string, color: string) =>
    request<Category>('/api/categories', {
      method: 'POST',
      body: JSON.stringify({ name, color }),
    }),

  updateCategory: (id: string, payload: { name?: string; color?: string }) =>
    request<Category>(`/api/categories/${id}`, {
      method: 'PATCH',
      body: JSON.stringify(payload),
    }),

  deleteCategory: (id: string) =>
    request<void>(`/api/categories/${id}`, { method: 'DELETE' }),

  getRecurring: () => request<RecurringSummaryResponse>('/api/recurring'),

  setRecurringOverride: (merchant_key: string, status: 'active' | 'dismissed' | 'auto') =>
    request<RecurringSummaryResponse>('/api/recurring/override', {
      method: 'POST',
      body: JSON.stringify({ merchant_key, status }),
    }),

  getPerkTemplates: () => request<CardPerkTemplate[]>('/api/perks/templates'),

  getPerks: (query?: PerksQueryParams) =>
    request<PerksDashboardResponse>(`/api/perks${buildPerksQuery(query)}`),

  createPerkCard: (
    payload: {
      template_id: string;
      card_name?: string;
      issuer?: string;
      account_id?: string | null;
      annual_fee?: number;
      renewal_month?: number;
      renewal_day?: number;
      card_color?: string;
    },
    query?: PerksQueryParams
  ) =>
    request<PerksDashboardResponse>(`/api/perks/cards${buildPerksQuery(query)}`, {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  updatePerkCard: (
    profileId: string,
    payload: {
      card_name?: string;
      issuer?: string;
      account_id?: string | null;
      clear_account?: boolean;
      annual_fee?: number;
      renewal_month?: number;
      renewal_day?: number;
      card_color?: string;
    },
    query?: PerksQueryParams
  ) =>
    request<PerksDashboardResponse>(
      `/api/perks/cards/${encodeURIComponent(profileId)}${buildPerksQuery(query)}`,
      {
        method: 'PATCH',
        body: JSON.stringify(payload),
      }
    ),

  deletePerkCard: (profileId: string, query?: PerksQueryParams) =>
    request<PerksDashboardResponse>(
      `/api/perks/cards/${encodeURIComponent(profileId)}${buildPerksQuery(query)}`,
      {
        method: 'DELETE',
      }
    ),

  createCardPerk: (
    profileId: string,
    payload: {
      name: string;
      description?: string;
      amount: number;
      december_bonus_amount?: number;
      cadence: PerkCadence;
      multi_year_interval?: number;
      tracking_mode: PerkTrackingMode;
      match_keywords?: string[];
      match_sign?: PerkMatchSign;
    },
    query?: PerksQueryParams
  ) =>
    request<PerksDashboardResponse>(
      `/api/perks/cards/${encodeURIComponent(profileId)}/perks${buildPerksQuery(query)}`,
      {
        method: 'POST',
        body: JSON.stringify(payload),
      }
    ),

  updateCardPerk: (
    perkId: string,
    payload: {
      name?: string;
      description?: string;
      amount?: number;
      december_bonus_amount?: number;
      cadence?: PerkCadence;
      multi_year_interval?: number;
      tracking_mode?: PerkTrackingMode;
      match_keywords?: string[];
      match_sign?: PerkMatchSign;
      is_active?: boolean;
    },
    query?: PerksQueryParams
  ) =>
    request<PerksDashboardResponse>(
      `/api/perks/items/${encodeURIComponent(perkId)}${buildPerksQuery(query)}`,
      {
        method: 'PATCH',
        body: JSON.stringify(payload),
      }
    ),

  deleteCardPerk: (perkId: string, query?: PerksQueryParams) =>
    request<PerksDashboardResponse>(
      `/api/perks/items/${encodeURIComponent(perkId)}${buildPerksQuery(query)}`,
      {
        method: 'DELETE',
      }
    ),

  setPerkUsage: (
    perkId: string,
    payload: {
      period_key?: string;
      is_marked_used?: boolean;
      manual_amount?: number | null;
      note?: string;
      clear_override?: boolean;
    },
    query?: PerksQueryParams
  ) =>
    request<PerksDashboardResponse>(
      `/api/perks/items/${encodeURIComponent(perkId)}/usage${buildPerksQuery(query)}`,
      {
        method: 'PUT',
        body: JSON.stringify(payload),
      }
    ),
};

function buildPerksQuery(query?: PerksQueryParams): string {
  if (!query) return '';
  const params = new URLSearchParams();
  if (query.start_date) params.set('start_date', query.start_date);
  if (query.end_date) params.set('end_date', query.end_date);
  if (!query.start_date && !query.end_date && query.year !== undefined) {
    params.set('year', String(query.year));
  }
  const qs = params.toString();
  return qs ? `?${qs}` : '';
}

export function formatCurrency(amount: number): string {
  const abs = Math.abs(amount);
  const formatted = new Intl.NumberFormat('en-US', {
    style: 'currency',
    currency: 'USD',
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  }).format(abs);
  return amount < 0 ? `-${formatted}` : formatted;
}

export function formatSignedCurrency(amount: number): string {
  if (amount > 0) return `+${formatCurrency(amount)}`;
  return formatCurrency(amount);
}

export function formatShortDate(isoDate: string): string {
  const [y, m, d] = isoDate.split('-').map(Number);
  const dt = new Date(y, m - 1, d);
  return dt.toLocaleDateString('en-US', { month: 'short', day: 'numeric' });
}

export function formatFullDateHeader(isoDate: string): string {
  const [y, m, d] = isoDate.split('-').map(Number);
  const dt = new Date(y, m - 1, d);
  return dt.toLocaleDateString('en-US', {
    weekday: 'short',
    month: 'short',
    day: 'numeric',
    year: 'numeric',
  });
}
