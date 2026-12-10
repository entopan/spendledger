import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { Loader2, Plus, ReceiptText, RefreshCw, Search, X } from 'lucide-react';
import { api, formatCurrency, formatFullDateHeader } from '../api/client';
import { TransactionSheet } from '../components/TransactionSheet';
import type {
  AccountType,
  Category,
  Institution,
  Transaction,
} from '../types/finance';

interface ExpensesPageProps {
  institutions: Institution[];
  categories: Category[];
  initialCategoryId: string;
  initialAccountId: string;
  refreshKey: number;
  syncing?: boolean;
  onClearExternalFilters: () => void;
  onDataMutated: () => void;
  onOpenLinkModal: () => void;
}

const PAGE_SIZE = 30;

const CHANNEL_LABELS: Record<string, string> = {
  zelle: 'Zelle',
  venmo: 'Venmo',
  check: 'Check',
  ach: 'ACH',
  card: 'Card',
};

export function ExpensesPage({
  institutions,
  categories,
  initialCategoryId,
  initialAccountId,
  refreshKey,
  syncing = false,
  onClearExternalFilters,
  onDataMutated,
  onOpenLinkModal,
}: ExpensesPageProps) {
  const [accountType, setAccountType] = useState<AccountType | 'all'>('all');
  const [accountId, setAccountId] = useState(initialAccountId);
  const [categoryId, setCategoryId] = useState(initialCategoryId);
  const [channel, setChannel] = useState('');
  const [search, setSearch] = useState('');
  const [debouncedSearch, setDebouncedSearch] = useState('');
  const [includeTransfers, setIncludeTransfers] = useState(false);

  const [items, setItems] = useState<Transaction[]>([]);
  const [totalCount, setTotalCount] = useState(0);
  const [totalSpend, setTotalSpend] = useState(0);
  const [hasLoaded, setHasLoaded] = useState(false);
  const [hasMore, setHasMore] = useState(false);
  const [nextOffset, setNextOffset] = useState<number | null>(null);
  const [loading, setLoading] = useState(true);
  const [loadingMore, setLoadingMore] = useState(false);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [retryKey, setRetryKey] = useState(0);
  const [editingTx, setEditingTx] = useState<Transaction | null>(null);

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
    setAccountId(initialAccountId);
  }, [initialAccountId]);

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
      account_type: accountType === 'all' ? undefined : accountType,
      account_id: accountId || undefined,
      category_id: categoryId || undefined,
      payment_channel: channel || undefined,
      search: debouncedSearch.trim() || undefined,
      include_transfers: includeTransfers,
    }),
    [accountType, accountId, categoryId, channel, debouncedSearch, includeTransfers]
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

  const hasActiveFilters =
    accountType !== 'all' ||
    accountId !== '' ||
    categoryId !== '' ||
    channel !== '' ||
    search.trim() !== '';

  const clearFilters = () => {
    setAccountType('all');
    setAccountId('');
    setCategoryId('');
    setChannel('');
    setSearch('');
    setDebouncedSearch('');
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

  return (
    <section>
      <div className="page-header">
        <div>
          <h1 className="page-title">Expenses</h1>
          <p className="page-subtitle">
            Filter by credit card, checking account, payment method, or category. Tap any row to
            edit.
          </p>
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

        <label className="toggle-label">
          <input
            id="expenses-transfers-toggle"
            type="checkbox"
            checked={includeTransfers}
            onChange={(e) => setIncludeTransfers(e.target.checked)}
          />
          <span>Show transfers</span>
        </label>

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
                <strong className="tabular">{totalCount}</strong> transactions
              </span>
            ) : (
              <span>
                Showing <strong className="tabular">{totalCount}</strong>{' '}
                {totalCount === 1 ? 'transaction' : 'transactions'}
              </span>
            )}
            {syncing && (
              <span className="syncing-inline">
                <RefreshCw size={12} className="spin" />
                Syncing…
              </span>
            )}
          </span>
          <span className="tabular">
            Net Spending: <strong>{formatCurrency(totalSpend)}</strong>
          </span>
        </div>
      )}

      {/* Transaction Groups */}
      {loading ? (
        <div className="card" style={{ padding: 36, textAlign: 'center', color: 'var(--ink-muted)' }}>
          Loading expenses…
        </div>
      ) : groupedByDate.length === 0 ? (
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
          ) : (
            'No transactions match your current filters.'
          )}
        </div>
      ) : (
        <>
          {groupedByDate.map(([txDate, txs]) => (
            <div key={txDate} className="date-group">
              <div className="date-group-header">{formatFullDateHeader(txDate)}</div>
              <div className="tx-list-card">
                {txs.map((tx) => (
                  <button
                    key={tx.id}
                    id={`tx-row-${tx.id}`}
                    type="button"
                    className="tx-row"
                    onClick={() => setEditingTx(tx)}
                  >
                    <div className="tx-left">
                      <span
                        className="tx-cat-dot"
                        style={{ background: tx.is_transfer ? 'var(--ink-muted)' : tx.category_color }}
                      />
                      <div className="tx-main">
                        <div className="tx-merchant">
                          <span>{tx.merchant_name}</span>
                          {tx.is_pending && <span className="pill pill-pending">Pending</span>}
                          {tx.is_transfer && <span className="pill pill-transfer">Transfer</span>}
                        </div>
                        <div className="tx-meta">
                          <span>
                            {tx.account_name} ••{tx.account_mask}
                          </span>
                          <span>•</span>
                          <span className="pill pill-category">{tx.category_name}</span>
                          {!tx.is_transfer && (
                            <span
                              className={`pill tabular ${
                                tx.category_confidence === 100
                                  ? 'pill-verified'
                                  : tx.category_confidence < 50
                                    ? 'pill-pending'
                                    : 'pill-transfer'
                              }`}
                              title={`Bank code: ${tx.bank_category_code || 'N/A'} (${tx.bank_category_label || 'None'})`}
                            >
                              {tx.category_confidence === 100
                                ? '100% ✓'
                                : `${tx.category_confidence}%`}
                            </span>
                          )}
                          {tx.payment_channel !== 'card' && (
                            <span className="pill pill-channel">
                              {CHANNEL_LABELS[tx.payment_channel] ?? tx.payment_channel}
                            </span>
                          )}
                        </div>
                        {tx.user_note && <div className="tx-note">{tx.user_note}</div>}
                      </div>
                    </div>

                    <div className="tx-right">
                      <div className={`tx-amount tabular ${tx.is_transfer ? 'transfer' : ''}`}>
                        {formatCurrency(tx.amount)}
                      </div>
                    </div>
                  </button>
                ))}
              </div>
            </div>
          ))}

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

      <TransactionSheet
        transaction={editingTx}
        categories={categories}
        onClose={() => setEditingTx(null)}
        onSaved={() => onDataMutated()}
      />
    </section>
  );
}
