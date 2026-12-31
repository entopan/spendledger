import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  Calendar,
  Check,
  Link2,
  Loader2,
  Plus,
  ReceiptText,
  RefreshCw,
  Search,
  TrendingUp,
  X,
} from 'lucide-react';
import { api, formatCurrency, formatFullDateHeader, formatShortDate } from '../api/client';
import { MerchantAvatar } from '../components/MerchantAvatar';
import { TransactionSheet } from '../components/TransactionSheet';
import {
  INCOME_SOURCE_OPTIONS,
  type AccountType,
  type Category,
  type Institution,
  type Transaction,
  type TransactionViewType,
} from '../types/finance';

interface ExpensesPageProps {
  institutions: Institution[];
  categories: Category[];
  initialCategoryId: string;
  initialAccountId: string;
  initialSearch?: string;
  initialViewType?: TransactionViewType;
  initialIncomeSource?: string;
  refreshKey: number;
  syncing?: boolean;
  onClearExternalFilters: () => void;
  onDataMutated: (updated?: Transaction, customToast?: string) => void;
  onOpenLinkModal: () => void;
}

const PAGE_SIZE = 30;

type DatePresetKey =
  | 'all'
  | 'this_month'
  | 'last_month'
  | 'last_3_months'
  | 'ytd'
  | 'custom';

type SortOptionKey = 'date:desc' | 'date:asc' | 'amount:desc' | 'amount:asc';

const DATE_PRESETS: { key: Exclude<DatePresetKey, 'custom'>; label: string }[] = [
  { key: 'all', label: 'All Time' },
  { key: 'this_month', label: 'This Month' },
  { key: 'last_month', label: 'Last Month' },
  { key: 'last_3_months', label: '3 Months' },
  { key: 'ytd', label: 'YTD' },
];

function formatLocalIsoDate(d: Date): string {
  const y = d.getFullYear();
  const m = String(d.getMonth() + 1).padStart(2, '0');
  const day = String(d.getDate()).padStart(2, '0');
  return `${y}-${m}-${day}`;
}

function resolveDatePreset(preset: Exclude<DatePresetKey, 'custom'>): {
  start: string;
  end: string;
} {
  if (preset === 'all') {
    return { start: '', end: '' };
  }
  const today = new Date();
  const y = today.getFullYear();
  const m = today.getMonth();

  if (preset === 'this_month') {
    return { start: formatLocalIsoDate(new Date(y, m, 1)), end: formatLocalIsoDate(today) };
  }
  if (preset === 'last_month') {
    return {
      start: formatLocalIsoDate(new Date(y, m - 1, 1)),
      end: formatLocalIsoDate(new Date(y, m, 0)),
    };
  }
  if (preset === 'last_3_months') {
    return {
      start: formatLocalIsoDate(new Date(y, m - 2, 1)),
      end: formatLocalIsoDate(today),
    };
  }
  // ytd
  return { start: formatLocalIsoDate(new Date(y, 0, 1)), end: formatLocalIsoDate(today) };
}

function formatReadableDateRange(startDate: string, endDate: string): string {
  const fmt = (iso: string, includeYear: boolean) => {
    const [y, m, d] = iso.split('-').map(Number);
    const dt = new Date(y, m - 1, d);
    return dt.toLocaleDateString('en-US', {
      month: 'short',
      day: 'numeric',
      ...(includeYear ? { year: 'numeric' } : {}),
    });
  };
  if (startDate && endDate) {
    const sameYear = startDate.slice(0, 4) === endDate.slice(0, 4);
    return `${fmt(startDate, !sameYear)} – ${fmt(endDate, true)}`;
  }
  if (startDate) return `From ${fmt(startDate, true)}`;
  if (endDate) return `Through ${fmt(endDate, true)}`;
  return '';
}

const CHANNEL_LABELS: Record<string, string> = {
  zelle: 'Zelle',
  venmo: 'Venmo',
  check: 'Check',
  ach: 'ACH',
  card: 'Card',
};

const INCOME_SOURCE_COLOR_MAP: Record<string, string> = Object.fromEntries(
  INCOME_SOURCE_OPTIONS.map((opt) => [opt.slug, opt.color])
);

export function ExpensesPage({
  institutions,
  categories,
  initialCategoryId,
  initialAccountId,
  initialSearch = '',
  initialViewType = 'expenses',
  initialIncomeSource = '',
  refreshKey,
  syncing = false,
  onClearExternalFilters,
  onDataMutated,
  onOpenLinkModal,
}: ExpensesPageProps) {
  const [viewType, setViewType] = useState<TransactionViewType>(initialViewType);
  const [incomeSource, setIncomeSource] = useState(initialIncomeSource);
  const [accountType, setAccountType] = useState<AccountType | 'all'>('all');
  const [accountId, setAccountId] = useState(initialAccountId);
  const [categoryId, setCategoryId] = useState(initialCategoryId);
  const [channel, setChannel] = useState('');
  const [search, setSearch] = useState(initialSearch);
  const [debouncedSearch, setDebouncedSearch] = useState(initialSearch);
  const [includeTransfers, setIncludeTransfers] = useState(false);
  const [datePreset, setDatePreset] = useState<DatePresetKey>('all');
  const [startDate, setStartDate] = useState('');
  const [endDate, setEndDate] = useState('');
  const [customPickerOpen, setCustomPickerOpen] = useState(false);
  const [sortOption, setSortOption] = useState<SortOptionKey>('date:desc');

  const [sortBy, sortDir] = sortOption.split(':') as ['date' | 'amount', 'desc' | 'asc'];

  const [items, setItems] = useState<Transaction[]>([]);
  const [totalCount, setTotalCount] = useState(0);
  const [totalSpend, setTotalSpend] = useState(0);
  const [totalIncome, setTotalIncome] = useState(0);
  const [hasLoaded, setHasLoaded] = useState(false);
  const [hasMore, setHasMore] = useState(false);
  const [nextOffset, setNextOffset] = useState<number | null>(null);
  const [loading, setLoading] = useState(true);
  const [loadingMore, setLoadingMore] = useState(false);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [retryKey, setRetryKey] = useState(0);
  const [editingTx, setEditingTx] = useState<Transaction | null>(null);
  const [confirmingTxId, setConfirmingTxId] = useState<string | null>(null);
  const [confirmPrompt, setConfirmPrompt] = useState<{
    tx: Transaction;
    displayMerchantName: string;
    otherExpenseCount: number;
    otherActionableCount: number;
    submitting: boolean;
    error: string | null;
  } | null>(null);

  const commitQuickConfirm = useCallback(
    async (tx: Transaction, applyToAll: boolean, displayMerchantName?: string) => {
      const updated = await api.updateTransaction(tx.id, {
        category_id: tx.category_id,
        apply_category_to_same_merchant: applyToAll,
      });
      setItems((prev) => prev.map((item) => (item.id === updated.id ? updated : item)));
      const totalConfirmed = (updated.updated_same_merchant_count ?? 0) + 1;
      const label = displayMerchantName || updated.merchant_name;
      const toastMsg =
        applyToAll && totalConfirmed > 1
          ? `Confirmed all ${totalConfirmed} "${label}" expenses as "${updated.category_name}" (100%).`
          : `Confirmed "${label}" as "${updated.category_name}" (100%).`;
      onDataMutated(updated, toastMsg);
    },
    [onDataMutated]
  );

  const handleQuickConfirm = useCallback(
    async (tx: Transaction) => {
      if (confirmingTxId || confirmPrompt?.submitting) return;
      setConfirmingTxId(tx.id);
      try {
        const info = await api.getSameMerchantCount(tx.id);
        const displayMerchantName = info.merchant_name || tx.merchant_name;
        const otherTotal = info.other_expense_count ?? 0;
        const otherActionable = info.other_unconfirmed_or_different_count ?? otherTotal;
        if (otherActionable > 0) {
          setConfirmPrompt({
            tx,
            displayMerchantName,
            otherExpenseCount: otherTotal,
            otherActionableCount: otherActionable,
            submitting: false,
            error: null,
          });
          return;
        }
        await commitQuickConfirm(tx, false, displayMerchantName);
      } catch (err) {
        onDataMutated(
          undefined,
          err instanceof Error ? err.message : 'Failed to confirm category.'
        );
      } finally {
        setConfirmingTxId(null);
      }
    },
    [commitQuickConfirm, confirmPrompt?.submitting, confirmingTxId, onDataMutated]
  );

  const handleConfirmPromptChoice = useCallback(
    async (applyToAll: boolean) => {
      if (!confirmPrompt || confirmPrompt.submitting) return;
      const targetTx = confirmPrompt.tx;
      const targetLabel = confirmPrompt.displayMerchantName;
      setConfirmPrompt((prev) => (prev ? { ...prev, submitting: true, error: null } : null));
      try {
        await commitQuickConfirm(targetTx, applyToAll, targetLabel);
        setConfirmPrompt(null);
      } catch (err) {
        setConfirmPrompt((prev) =>
          prev
            ? {
                ...prev,
                submitting: false,
                error: err instanceof Error ? err.message : 'Failed to confirm category.',
              }
            : null
        );
      }
    },
    [commitQuickConfirm, confirmPrompt]
  );

  const sentinelRef = useRef<HTMLDivElement | null>(null);
  const requestSeqRef = useRef(0);
  const loadingMoreRef = useRef(false);
  const loadedCountRef = useRef(0);
  const hasLoadedRef = useRef(false);
  const prevFilterKeyRef = useRef<string | null>(null);

  useEffect(() => {
    setCategoryId(initialCategoryId);
  }, [initialCategoryId]);

  useEffect(() => {
    setSearch(initialSearch);
    setDebouncedSearch(initialSearch);
  }, [initialSearch]);

  useEffect(() => {
    setAccountId(initialAccountId);
  }, [initialAccountId]);

  useEffect(() => {
    setViewType(initialViewType);
  }, [initialViewType]);

  useEffect(() => {
    setIncomeSource(initialIncomeSource);
  }, [initialIncomeSource]);

  useEffect(() => {
    if (!search.trim()) {
      setDebouncedSearch('');
      return;
    }
    const timer = window.setTimeout(() => setDebouncedSearch(search), 180);
    return () => window.clearTimeout(timer);
  }, [search]);

  const allAccounts = useMemo(
    () => institutions.flatMap((i) => i.accounts),
    [institutions]
  );

  const activeFilters = useMemo(
    () => ({
      tx_type: viewType,
      income_source: viewType === 'income' ? incomeSource || undefined : undefined,
      account_type: accountType === 'all' ? undefined : accountType,
      account_id: accountId || undefined,
      category_id: viewType !== 'income' ? categoryId || undefined : undefined,
      payment_channel: channel || undefined,
      search: debouncedSearch.trim() || undefined,
      include_transfers: viewType === 'income' ? false : includeTransfers,
      start_date: startDate || undefined,
      end_date: endDate || undefined,
      sort_by: sortBy,
      sort_dir: sortDir,
    }),
    [
      viewType,
      incomeSource,
      accountType,
      accountId,
      categoryId,
      channel,
      debouncedSearch,
      includeTransfers,
      startDate,
      endDate,
      sortBy,
      sortDir,
    ]
  );

  const filterKey = useMemo(() => JSON.stringify(activeFilters), [activeFilters]);

  useEffect(() => {
    const seq = ++requestSeqRef.current;
    loadingMoreRef.current = false;
    setLoadingMore(false);
    setLoadError(null);

    const filtersChanged = prevFilterKeyRef.current !== filterKey;
    prevFilterKeyRef.current = filterKey;

    const isRefreshInPlace = !filtersChanged && hasLoadedRef.current;
    const fetchLimit = isRefreshInPlace
      ? Math.min(500, Math.max(PAGE_SIZE, loadedCountRef.current))
      : PAGE_SIZE;

    if (!isRefreshInPlace) {
      setLoading(true);
    }

    api
      .getTransactions({
        ...activeFilters,
        limit: fetchLimit,
        offset: 0,
      })
      .then((res) => {
        if (seq !== requestSeqRef.current) return;
        setItems(res.items);
        loadedCountRef.current = res.items.length;
        setTotalCount(res.total_count);
        setTotalSpend(res.total_spend);
        setTotalIncome(res.total_income ?? 0);
        const more = Boolean(res.has_more && res.items.length > 0);
        setHasMore(more);
        setNextOffset(more ? res.next_offset : null);
        hasLoadedRef.current = true;
        setHasLoaded(true);
      })
      .catch((err) => {
        if (seq !== requestSeqRef.current) return;
        setLoadError(err instanceof Error ? err.message : 'Failed to load transactions.');
      })
      .finally(() => {
        if (seq === requestSeqRef.current) {
          setLoading(false);
        }
      });
  }, [activeFilters, filterKey, refreshKey, retryKey]);

  const loadMore = useCallback(async () => {
    if (!hasMore || loading || loadingMoreRef.current) return;
    const offset = nextOffset ?? loadedCountRef.current;
    const seq = requestSeqRef.current;

    loadingMoreRef.current = true;
    setLoadingMore(true);
    setLoadError(null);

    try {
      const res = await api.getTransactions({
        ...activeFilters,
        limit: PAGE_SIZE,
        offset,
      });
      if (seq !== requestSeqRef.current) return;

      setItems((prev) => {
        const seen = new Set(prev.map((t) => t.id));
        const merged = [...prev];
        for (const item of res.items) {
          if (!seen.has(item.id)) {
            seen.add(item.id);
            merged.push(item);
          }
        }
        loadedCountRef.current = merged.length;
        return merged;
      });
      setTotalCount(res.total_count);
      setTotalSpend(res.total_spend);
      setTotalIncome(res.total_income ?? 0);
      const more = Boolean(res.has_more && res.items.length > 0);
      setHasMore(more);
      setNextOffset(more ? res.next_offset : null);
    } catch (err) {
      if (seq !== requestSeqRef.current) return;
      setLoadError(err instanceof Error ? err.message : 'Failed to load more transactions.');
    } finally {
      if (seq === requestSeqRef.current) {
        loadingMoreRef.current = false;
        setLoadingMore(false);
      }
    }
  }, [activeFilters, hasMore, loading, nextOffset]);

  useEffect(() => {
    const el = sentinelRef.current;
    if (!el || !hasMore || loading || loadingMore || loadError) return;
    if (typeof IntersectionObserver === 'undefined') return;

    const observer = new IntersectionObserver(
      (entries) => {
        if (entries.some((entry) => entry.isIntersecting)) {
          loadMore();
        }
      },
      { root: null, rootMargin: '280px 0px', threshold: 0 }
    );
    observer.observe(el);
    return () => observer.disconnect();
  }, [hasMore, loading, loadingMore, loadError, loadMore]);

  const groupedByDate = useMemo(() => {
    const map = new Map<string, Transaction[]>();
    for (const tx of items) {
      const list = map.get(tx.date) ?? [];
      list.push(tx);
      map.set(tx.date, list);
    }
    return Array.from(map.entries());
  }, [items]);

  const hasDateFilter = startDate !== '' || endDate !== '';
  const readableDateRange = useMemo(
    () => formatReadableDateRange(startDate, endDate),
    [startDate, endDate]
  );

  const applyDatePreset = (preset: Exclude<DatePresetKey, 'custom'>) => {
    const resolved = resolveDatePreset(preset);
    setDatePreset(preset);
    setStartDate(resolved.start);
    setEndDate(resolved.end);
    setCustomPickerOpen(false);
  };

  const handleStartDateChange = (nextStart: string) => {
    setStartDate(nextStart);
    if (nextStart && endDate && nextStart > endDate) {
      setEndDate(nextStart);
    }
    setDatePreset(nextStart || endDate ? 'custom' : 'all');
  };

  const handleEndDateChange = (nextEnd: string) => {
    setEndDate(nextEnd);
    if (startDate && nextEnd && nextEnd < startDate) {
      setStartDate(nextEnd);
    }
    setDatePreset(startDate || nextEnd ? 'custom' : 'all');
  };

  const clearDates = () => {
    setDatePreset('all');
    setStartDate('');
    setEndDate('');
    setCustomPickerOpen(false);
  };

  const hasActiveFilters =
    accountType !== 'all' ||
    accountId !== '' ||
    categoryId !== '' ||
    incomeSource !== '' ||
    channel !== '' ||
    search.trim() !== '' ||
    sortOption !== 'date:desc' ||
    hasDateFilter;

  const clearFilters = () => {
    setAccountType('all');
    setAccountId('');
    setCategoryId('');
    setIncomeSource('');
    setChannel('');
    setSearch('');
    setDebouncedSearch('');
    setSortOption('date:desc');
    clearDates();
    onClearExternalFilters();
  };

  if (allAccounts.length === 0) {
    return (
      <section>
        <div className="page-header">
          <div>
            <h1 className="page-title">Expenses</h1>
            <p className="page-subtitle">
              Inspect transactions across credit cards and checking accounts.
            </p>
          </div>
        </div>

        <div className="empty-state">
          <div className="empty-icon">
            <ReceiptText size={24} />
          </div>
          <h2 className="empty-title">No expenses to display yet</h2>
          <p className="empty-desc">
            Link a bank account to inspect card purchases, Zelle transfers, Venmo payments, and
            checks.
          </p>
          <button type="button" className="btn btn-primary" onClick={onOpenLinkModal}>
            <Plus size={16} />
            Link Bank Account
          </button>
        </div>
      </section>
    );
  }

  const renderTransactionRow = (tx: Transaction, showInlineDate: boolean) => {
    const isIncomeRow = Boolean(tx.is_income && !tx.is_transfer);
    const avatarColor = isIncomeRow
      ? INCOME_SOURCE_COLOR_MAP[tx.income_source || ''] ?? '#34C759'
      : tx.category_color;
    const isConfirming = confirmingTxId === tx.id;

    return (
      <div
        key={tx.id}
        id={`tx-row-${tx.id}`}
        role="button"
        tabIndex={0}
        className="tx-row"
        onClick={() => setEditingTx(tx)}
        onKeyDown={(e) => {
          if (e.target !== e.currentTarget) return;
          if (e.key === 'Enter' || e.key === ' ') {
            e.preventDefault();
            setEditingTx(tx);
          }
        }}
      >
        <div className="tx-left">
          <MerchantAvatar
            name={tx.merchant_name}
            color={avatarColor}
            muted={tx.is_transfer}
          />
          <div className="tx-main">
            <div className="tx-merchant">
              <span>{tx.merchant_name}</span>
              {tx.is_pending && <span className="pill pill-pending">Pending</span>}
              {isIncomeRow && (
                <span className="pill pill-income">
                  <TrendingUp size={11} />
                  <span>Income</span>
                </span>
              )}
              {tx.is_transfer && (
                <span
                  className={`pill ${tx.transfer_partner ? 'pill-paired' : 'pill-transfer'}`}
                >
                  {tx.transfer_partner && <Link2 size={11} />}
                  <span>
                    {tx.transfer_match_type === 'same_card_offset' ||
                    tx.transfer_match_type === 'same_account_offset'
                      ? 'Paired Offset'
                      : tx.transfer_match_type === 'cross_account'
                        ? 'Paired Transfer'
                        : tx.transfer_partner
                          ? 'Paired'
                          : 'Transfer'}
                  </span>
                </span>
              )}
            </div>
            <div className="tx-meta">
              {showInlineDate && (
                <>
                  <span className="tabular">{formatShortDate(tx.date)}</span>
                  <span>•</span>
                </>
              )}
              <span>
                {tx.account_name} ••{tx.account_mask}
              </span>
              {isIncomeRow ? (
                <span className="pill pill-income-source">
                  {tx.income_source_label || 'Other Income'}
                </span>
              ) : (
                <>
                  <span className="pill pill-category">{tx.category_name}</span>
                  {!tx.is_transfer &&
                    (tx.category_confidence === 100 ? (
                      <span
                        className="pill tabular pill-verified"
                        title={`Bank code: ${tx.bank_category_code || 'N/A'} (${tx.bank_category_label || 'None'})`}
                      >
                        100% ✓
                      </span>
                    ) : (
                      <button
                        id={`tx-confirm-${tx.id}`}
                        type="button"
                        className={`pill pill-confirm-btn tabular ${
                          tx.category_confidence < 50 ? 'pill-confirm-low' : 'pill-confirm-mid'
                        }`}
                        disabled={Boolean(confirmingTxId)}
                        aria-label={`Confirm ${tx.merchant_name} category as ${tx.category_name}`}
                        title={`Tap to confirm "${tx.category_name}" at 100% confidence`}
                        onClick={(e) => {
                          e.stopPropagation();
                          void handleQuickConfirm(tx);
                        }}
                      >
                        {isConfirming ? (
                          <Loader2 size={11} className="spin" />
                        ) : (
                          <Check size={11} strokeWidth={2.6} />
                        )}
                        <span>
                          {isConfirming
                            ? 'Checking…'
                            : `${tx.category_confidence}% · Confirm`}
                        </span>
                      </button>
                    ))}
                </>
              )}
              {tx.payment_channel !== 'card' && (
                <span className="pill pill-channel">
                  {CHANNEL_LABELS[tx.payment_channel] ?? tx.payment_channel}
                </span>
              )}
            </div>
            {tx.transfer_partner && (
              <div className="tx-pair-hint">
                <Link2 size={11} />
                <span>
                  Paired with {tx.transfer_partner.merchant_name} (
                  {formatCurrency(tx.transfer_partner.amount)} ·{' '}
                  {formatShortDate(tx.transfer_partner.date)})
                </span>
              </div>
            )}
            {tx.user_note && <div className="tx-note">{tx.user_note}</div>}
          </div>
        </div>

        <div className="tx-right">
          <div
            className={`tx-amount tabular ${
              tx.is_transfer
                ? 'transfer'
                : isIncomeRow
                  ? 'income-pos'
                  : tx.amount < 0
                    ? 'credit-offset'
                    : ''
            }`}
          >
            {isIncomeRow
              ? `+${formatCurrency(Math.abs(tx.amount))}`
              : formatCurrency(tx.amount)}
          </div>
        </div>
      </div>
    );
  };

  return (
    <section>
      <div className="page-header">
        <div>
          <h1 className="page-title">
            {viewType === 'income'
              ? 'Income'
              : viewType === 'all'
                ? 'All Activity'
                : 'Expenses'}
          </h1>
          <p className="page-subtitle">
            {viewType === 'income'
              ? 'Labeled income deposits • Internal transfers excluded by default. Tap any row to edit.'
              : 'Filter by date range, account, payment method, or category. Tap any row to edit.'}
          </p>
        </div>

        <div className="ledger-header-controls">
          <div className="segmented ledger-view-segmented" role="tablist" aria-label="Transaction view">
            <button
              id="ledger-view-expenses"
              type="button"
              role="tab"
              aria-selected={viewType === 'expenses'}
              className={`segmented-btn ${viewType === 'expenses' ? 'active' : ''}`}
              onClick={() => {
                setViewType('expenses');
                setIncomeSource('');
              }}
            >
              Expenses
            </button>
            <button
              id="ledger-view-income"
              type="button"
              role="tab"
              aria-selected={viewType === 'income'}
              className={`segmented-btn ${viewType === 'income' ? 'active' : ''}`}
              onClick={() => {
                setViewType('income');
                setCategoryId('');
              }}
            >
              Income
            </button>
            <button
              id="ledger-view-all"
              type="button"
              role="tab"
              aria-selected={viewType === 'all'}
              className={`segmented-btn ${viewType === 'all' ? 'active' : ''}`}
              onClick={() => setViewType('all')}
            >
              All
            </button>
          </div>

          <div className="segmented" role="tablist" aria-label="Filter by account type">
            <button
              id="expenses-tab-all"
              type="button"
              className={`segmented-btn ${accountType === 'all' ? 'active' : ''}`}
              onClick={() => {
                setAccountType('all');
                setAccountId('');
              }}
            >
              All
            </button>
            <button
              id="expenses-tab-credit"
              type="button"
              className={`segmented-btn ${accountType === 'credit' ? 'active' : ''}`}
              onClick={() => {
                setAccountType('credit');
                setAccountId('');
              }}
            >
              Credit Cards
            </button>
            <button
              id="expenses-tab-checking"
              type="button"
              className={`segmented-btn ${accountType === 'depository' ? 'active' : ''}`}
              onClick={() => {
                setAccountType('depository');
                setAccountId('');
              }}
            >
              Checking
            </button>
          </div>
        </div>
      </div>

      {/* Date Range Selector */}
      <div className="date-range-bar">
        <div className="date-presets-row" role="group" aria-label="Filter by date range">
          <span className="date-presets-icon" aria-hidden="true">
            <Calendar size={14} />
          </span>
          {DATE_PRESETS.map((preset) => (
            <button
              key={preset.key}
              id={`expenses-date-${preset.key}`}
              type="button"
              className={`date-preset-chip ${
                !customPickerOpen && datePreset === preset.key ? 'active' : ''
              }`}
              onClick={() => applyDatePreset(preset.key)}
            >
              {preset.label}
            </button>
          ))}
          <button
            id="expenses-date-custom"
            type="button"
            className={`date-preset-chip ${
              customPickerOpen || datePreset === 'custom' ? 'active' : ''
            }`}
            aria-expanded={customPickerOpen}
            onClick={() => setCustomPickerOpen((open) => !open)}
          >
            Custom
          </button>
        </div>

        {customPickerOpen ? (
          <div className="date-custom-grid">
            <label className="date-field">
              <span className="date-field-label">From</span>
              <input
                id="expenses-start-date"
                type="date"
                className="input date-input tabular"
                value={startDate}
                max={endDate || undefined}
                onChange={(e) => handleStartDateChange(e.target.value)}
              />
            </label>
            <label className="date-field">
              <span className="date-field-label">To</span>
              <input
                id="expenses-end-date"
                type="date"
                className="input date-input tabular"
                value={endDate}
                min={startDate || undefined}
                onChange={(e) => handleEndDateChange(e.target.value)}
              />
            </label>
            <div className="date-custom-footer">
              <span>{readableDateRange || 'Pick a start and/or end date'}</span>
              {hasDateFilter && (
                <button
                  id="expenses-clear-dates-btn"
                  type="button"
                  className="date-link-btn"
                  onClick={clearDates}
                >
                  Clear dates
                </button>
              )}
            </div>
          </div>
        ) : (
          hasDateFilter && (
            <div className="date-active-row">
              <span className="date-active-label tabular">{readableDateRange}</span>
              <span className="date-active-actions">
                <button
                  type="button"
                  className="date-link-btn"
                  onClick={() => setCustomPickerOpen(true)}
                >
                  Edit
                </button>
                <button
                  type="button"
                  className="date-link-btn"
                  aria-label="Clear date filter"
                  onClick={clearDates}
                >
                  Clear
                </button>
              </span>
            </div>
          )
        )}
      </div>

      {/* Filter Bar */}
      <div className="filter-bar">
        <div className="search-wrap">
          <Search size={15} />
          <input
            id="expenses-search-input"
            className="input search-input"
            placeholder="Search merchant, Zelle, check #, or note…"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
          />
        </div>

        <select
          id="expenses-account-filter"
          className="select"
          aria-label="Filter by specific account"
          value={accountId}
          onChange={(e) => setAccountId(e.target.value)}
        >
          <option value="">All Accounts</option>
          {allAccounts
            .filter((a) => accountType === 'all' || a.type === accountType)
            .map((a) => (
              <option key={a.id} value={a.id}>
                {a.name} (••{a.mask})
              </option>
            ))}
        </select>

        {viewType === 'income' ? (
          <select
            id="expenses-income-source-filter"
            className="select"
            aria-label="Filter by income source"
            value={incomeSource}
            onChange={(e) => setIncomeSource(e.target.value)}
          >
            <option value="">All Income Sources</option>
            {INCOME_SOURCE_OPTIONS.map((opt) => (
              <option key={opt.slug} value={opt.slug}>
                {opt.label}
              </option>
            ))}
          </select>
        ) : (
          <select
            id="expenses-category-filter"
            className="select"
            aria-label="Filter by category"
            value={categoryId}
            onChange={(e) => setCategoryId(e.target.value)}
          >
            <option value="">All Categories</option>
            {categories.map((c) => (
              <option key={c.id} value={c.id}>
                {c.name}
              </option>
            ))}
          </select>
        )}

        <select
          id="expenses-channel-filter"
          className="select"
          aria-label="Filter by payment channel"
          value={channel}
          onChange={(e) => setChannel(e.target.value)}
        >
          <option value="">All Channels</option>
          <option value="card">Credit Card</option>
          <option value="zelle">Zelle</option>
          <option value="venmo">Venmo</option>
          <option value="check">Check</option>
          <option value="ach">ACH</option>
        </select>

        <select
          id="expenses-sort-select"
          className="select"
          aria-label="Sort transactions"
          value={sortOption}
          onChange={(e) => setSortOption(e.target.value as SortOptionKey)}
        >
          <option value="date:desc">Sort: Date (Newest)</option>
          <option value="date:asc">Sort: Date (Oldest)</option>
          <option value="amount:desc">Sort: Amount (High → Low)</option>
          <option value="amount:asc">Sort: Amount (Low → High)</option>
        </select>

        {viewType !== 'income' && (
          <label className="toggle-label">
            <input
              id="expenses-transfers-toggle"
              type="checkbox"
              checked={includeTransfers}
              onChange={(e) => setIncludeTransfers(e.target.checked)}
            />
            <span>Show transfers</span>
          </label>
        )}

        {hasActiveFilters && (
          <button type="button" className="btn btn-ghost btn-sm" onClick={clearFilters}>
            <X size={14} />
            Reset
          </button>
        )}
      </div>

      {/* Summary Strip */}
      {hasLoaded && (
        <div className="ledger-summary-strip">
          <span className="ledger-summary-left">
            {items.length < totalCount ? (
              <span>
                Showing <strong className="tabular">{items.length}</strong> of{' '}
                <strong className="tabular">{totalCount}</strong>{' '}
                {viewType === 'income' ? 'incomes' : 'transactions'}
              </span>
            ) : (
              <span>
                Showing <strong className="tabular">{totalCount}</strong>{' '}
                {viewType === 'income'
                  ? totalCount === 1
                    ? 'income'
                    : 'incomes'
                  : totalCount === 1
                    ? 'transaction'
                    : 'transactions'}
              </span>
            )}
            {syncing && (
              <span className="syncing-inline">
                <RefreshCw size={12} className="spin" />
                Syncing…
              </span>
            )}
          </span>
          <span className="ledger-summary-totals tabular">
            {viewType === 'income' ? (
              <span>
                Total Income:{' '}
                <strong className="income-val-pos">
                  {totalIncome > 0 ? `+${formatCurrency(totalIncome)}` : formatCurrency(0)}
                </strong>
              </span>
            ) : viewType === 'all' ? (
              <>
                {totalIncome > 0 && (
                  <span>
                    Income:{' '}
                    <strong className="income-val-pos">+{formatCurrency(totalIncome)}</strong>
                  </span>
                )}
                <span>
                  Spending: <strong>{formatCurrency(totalSpend)}</strong>
                </span>
              </>
            ) : (
              <span>
                Net Spending: <strong>{formatCurrency(totalSpend)}</strong>
              </span>
            )}
          </span>
        </div>
      )}

      {/* Transaction Groups */}
      {loading ? (
        <div className="card" style={{ padding: 36, textAlign: 'center', color: 'var(--ink-muted)' }}>
          {viewType === 'income' ? 'Loading income…' : 'Loading expenses…'}
        </div>
      ) : items.length === 0 ? (
        <div className="card" style={{ padding: 36, textAlign: 'center', color: 'var(--ink-muted)' }}>
          {loadError ? (
            <div className="load-more-error">
              <span>{loadError}</span>
              <button
                type="button"
                className="btn btn-secondary btn-sm"
                onClick={() => setRetryKey((k) => k + 1)}
              >
                Retry
              </button>
            </div>
          ) : viewType === 'income' ? (
            'No income transactions match your filters. Paired internal transfers are excluded by default.'
          ) : (
            'No transactions match your current filters.'
          )}
        </div>
      ) : (
        <>
          {sortBy === 'amount' ? (
            <div className="date-group">
              <div className="date-group-header">
                {sortDir === 'desc' ? 'Highest to Lowest Amount' : 'Lowest to Highest Amount'}
              </div>
              <div className="tx-list-card">
                {items.map((tx) => renderTransactionRow(tx, true))}
              </div>
            </div>
          ) : (
            groupedByDate.map(([txDate, txs]) => (
              <div key={txDate} className="date-group">
                <div className="date-group-header">{formatFullDateHeader(txDate)}</div>
                <div className="tx-list-card">
                  {txs.map((tx) => renderTransactionRow(tx, false))}
                </div>
              </div>
            ))
          )}

          {/* Infinite Scroll Sentinel & Status Footer */}
          <div ref={sentinelRef} className="load-more-footer" aria-live="polite">
            {loadingMore ? (
              <div className="load-more-status">
                <Loader2 size={16} className="spin" />
                <span>Loading more transactions…</span>
              </div>
            ) : loadError ? (
              <div className="load-more-error">
                <span>{loadError}</span>
                <button
                  type="button"
                  className="btn btn-secondary btn-sm"
                  onClick={() => loadMore()}
                >
                  Retry
                </button>
              </div>
            ) : hasMore ? (
              <button
                id="expenses-load-more-btn"
                type="button"
                className="btn btn-secondary btn-sm"
                onClick={() => loadMore()}
              >
                Load more ({Math.max(0, totalCount - items.length)} remaining)
              </button>
            ) : totalCount > PAGE_SIZE ? (
              <div className="load-more-end">
                All {totalCount} transactions loaded
              </div>
            ) : null}
          </div>
        </>
      )}

      {confirmPrompt && (
        <div
          id="quick-confirm-modal"
          className="overlay"
          role="dialog"
          aria-modal="true"
          aria-labelledby="quick-confirm-title"
          onClick={(e) => {
            if (e.target === e.currentTarget && !confirmPrompt.submitting) {
              setConfirmPrompt(null);
            }
          }}
        >
          <div className="modal-panel quick-confirm-panel">
            <div className="modal-header">
              <div>
                <h2 id="quick-confirm-title" className="modal-title">
                  Confirm Category
                </h2>
                <div className="card-meta">Same merchant detected</div>
              </div>
              <button
                type="button"
                className="icon-btn"
                aria-label="Cancel"
                disabled={confirmPrompt.submitting}
                onClick={() => setConfirmPrompt(null)}
              >
                <X size={17} />
              </button>
            </div>

            <div className="quick-confirm-summary">
              <div className="quick-confirm-summary-left">
                <MerchantAvatar
                  name={confirmPrompt.displayMerchantName}
                  color={confirmPrompt.tx.category_color}
                />
                <div style={{ minWidth: 0 }}>
                  <div className="quick-confirm-merchant">
                    {confirmPrompt.displayMerchantName}
                  </div>
                  <div className="quick-confirm-cat-row">
                    <span className="pill pill-category">{confirmPrompt.tx.category_name}</span>
                    <span className="pill pill-verified tabular">100% ✓</span>
                  </div>
                </div>
              </div>
              <div className="quick-confirm-amount tabular">
                {formatCurrency(confirmPrompt.tx.amount)}
              </div>
            </div>

            <p className="quick-confirm-message">
              {confirmPrompt.otherActionableCount === confirmPrompt.otherExpenseCount ? (
                <>
                  There{' '}
                  {confirmPrompt.otherExpenseCount === 1
                    ? 'is 1 other expense'
                    : `are ${confirmPrompt.otherExpenseCount} other expenses`}{' '}
                  from <strong>{confirmPrompt.displayMerchantName}</strong>. Categorize all{' '}
                  <strong>{confirmPrompt.otherExpenseCount + 1}</strong> as{' '}
                  <strong>{confirmPrompt.tx.category_name}</strong> (100% confidence) and remember
                  for future syncs?
                </>
              ) : (
                <>
                  Found{' '}
                  <strong>
                    {confirmPrompt.otherActionableCount} other{' '}
                    {confirmPrompt.otherActionableCount === 1 ? 'expense' : 'expenses'}
                  </strong>{' '}
                  from <strong>{confirmPrompt.displayMerchantName}</strong> not yet confirmed as{' '}
                  <strong>{confirmPrompt.tx.category_name}</strong> ({confirmPrompt.otherExpenseCount}{' '}
                  other total). Categorize all{' '}
                  <strong>{confirmPrompt.otherExpenseCount + 1}</strong> as{' '}
                  <strong>{confirmPrompt.tx.category_name}</strong> (100% confidence) and remember
                  for future syncs?
                </>
              )}
            </p>

            {confirmPrompt.error && (
              <div
                style={{
                  padding: '9px 12px',
                  borderRadius: 10,
                  background: 'var(--danger-bg)',
                  color: 'var(--danger)',
                  fontSize: 13,
                  marginBottom: 12,
                }}
              >
                {confirmPrompt.error}
              </div>
            )}

            <div className="quick-confirm-actions">
              <button
                id="quick-confirm-all-btn"
                type="button"
                className="btn btn-primary"
                disabled={confirmPrompt.submitting}
                onClick={() => void handleConfirmPromptChoice(true)}
              >
                <Check size={15} />
                <span>
                  {confirmPrompt.submitting
                    ? 'Updating…'
                    : `Yes, all ${confirmPrompt.otherExpenseCount + 1} as ${confirmPrompt.tx.category_name}`}
                </span>
              </button>
              <button
                id="quick-confirm-one-btn"
                type="button"
                className="btn btn-secondary"
                disabled={confirmPrompt.submitting}
                onClick={() => void handleConfirmPromptChoice(false)}
              >
                Only this expense
              </button>
            </div>
          </div>
        </div>
      )}

      <TransactionSheet
        transaction={editingTx}
        categories={categories}
        onClose={() => setEditingTx(null)}
        onSaved={(updated) => {
          setItems((prev) => prev.map((item) => (item.id === updated.id ? updated : item)));
          onDataMutated(updated);
        }}
      />
    </section>
  );
}
