import { useEffect, useMemo, useState } from 'react';
import { Plus, ReceiptText, Search, X } from 'lucide-react';
import { api, formatCurrency, formatFullDateHeader } from '../api/client';
import { TransactionSheet } from '../components/TransactionSheet';
import type {
  AccountType,
  Category,
  Institution,
  Transaction,
  TransactionListResponse,
} from '../types/finance';

interface ExpensesPageProps {
  institutions: Institution[];
  categories: Category[];
  initialCategoryId: string;
  initialAccountId: string;
  refreshKey: number;
  onClearExternalFilters: () => void;
  onDataMutated: () => void;
  onOpenLinkModal: () => void;
}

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
  onClearExternalFilters,
  onDataMutated,
  onOpenLinkModal,
}: ExpensesPageProps) {
  const [accountType, setAccountType] = useState<AccountType | 'all'>('all');
  const [accountId, setAccountId] = useState(initialAccountId);
  const [categoryId, setCategoryId] = useState(initialCategoryId);
  const [channel, setChannel] = useState('');
  const [search, setSearch] = useState('');
  const [includeTransfers, setIncludeTransfers] = useState(false);

  const [data, setData] = useState<TransactionListResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [editingTx, setEditingTx] = useState<Transaction | null>(null);

  useEffect(() => {
    setCategoryId(initialCategoryId);
  }, [initialCategoryId]);

  useEffect(() => {
    setAccountId(initialAccountId);
  }, [initialAccountId]);

  const allAccounts = useMemo(
    () => institutions.flatMap((i) => i.accounts),
    [institutions]
  );

  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    api
      .getTransactions({
        account_type: accountType === 'all' ? undefined : accountType,
        account_id: accountId || undefined,
        category_id: categoryId || undefined,
        payment_channel: channel || undefined,
        search: search || undefined,
        include_transfers: includeTransfers,
      })
      .then((res) => {
        if (!cancelled) setData(res);
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [accountType, accountId, categoryId, channel, search, includeTransfers, refreshKey]);

  const groupedByDate = useMemo(() => {
    if (!data) return [];
    const map = new Map<string, Transaction[]>();
    for (const tx of data.items) {
      const list = map.get(tx.date) ?? [];
      list.push(tx);
      map.set(tx.date, list);
    }
    return Array.from(map.entries());
  }, [data]);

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
            Link a fake bank account to inspect card purchases, Zelle transfers, Venmo payments, and
            checks.
          </p>
          <button type="button" className="btn btn-primary" onClick={onOpenLinkModal}>
            <Plus size={16} />
            Link a Fake Bank Account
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
      {data && (
        <div className="ledger-summary-strip">
          <span>
            Showing <strong>{data.total_count}</strong>{' '}
            {data.total_count === 1 ? 'transaction' : 'transactions'}
          </span>
          <span className="tabular">
            Net Spending: <strong>{formatCurrency(data.total_spend)}</strong>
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
          No transactions match your current filters.
        </div>
      ) : (
        groupedByDate.map(([txDate, txs]) => (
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
        ))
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
