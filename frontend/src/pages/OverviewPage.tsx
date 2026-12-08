import { useState } from 'react';
import {
  ArrowDownRight,
  ArrowUpRight,
  Building2,
  ChevronRight,
  CreditCard,
  Landmark,
  Plus,
} from 'lucide-react';
import { formatCurrency } from '../api/client';
import { DonutChart } from '../components/DonutChart';
import { MonthlyBarChart } from '../components/MonthlyBarChart';
import type { AccountType, PeriodKey, SummaryResponse } from '../types/finance';

interface OverviewPageProps {
  summary: SummaryResponse | null;
  loading: boolean;
  period: PeriodKey;
  accountScope: AccountType | 'all';
  onChangePeriod: (p: PeriodKey) => void;
  onChangeScope: (s: AccountType | 'all') => void;
  onDrillToCategory: (categoryId: string) => void;
  onDrillToAccount: (accountId: string) => void;
  onOpenLinkModal: () => void;
}

const PERIOD_OPTIONS: { key: PeriodKey; label: string }[] = [
  { key: 'this_month', label: 'This Month' },
  { key: 'last_month', label: 'Last Month' },
  { key: 'last_3_months', label: '3 Months' },
  { key: 'ytd', label: 'YTD' },
];

export function OverviewPage({
  summary,
  loading,
  period,
  accountScope,
  onChangePeriod,
  onChangeScope,
  onDrillToCategory,
  onDrillToAccount,
  onOpenLinkModal,
}: OverviewPageProps) {
  const [hoveredCatId, setHoveredCatId] = useState<string | null>(null);

  if (!loading && summary && summary.linked_account_count === 0) {
    return (
      <section>
        <div className="page-header">
          <div>
            <h1 className="page-title">Spending Overview</h1>
            <p className="page-subtitle">
              Track credit cards and checking expenses in one calm view.
            </p>
          </div>
        </div>

        <div className="empty-state">
          <div className="empty-icon">
            <Building2 size={24} />
          </div>
          <h2 className="empty-title">No bank accounts linked yet</h2>
          <p className="empty-desc">
            Connect your bank accounts via Plaid (or pick a fake demo bank to test offline) to view
            credit card, Zelle, Venmo, and check spending.
          </p>
          <button
            id="empty-link-bank-btn"
            type="button"
            className="btn btn-primary"
            onClick={onOpenLinkModal}
          >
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
          <h1 className="page-title">Spending Overview</h1>
          <p className="page-subtitle">
            {summary
              ? `${summary.start_date} to ${summary.end_date} • ${summary.transaction_count} expenses`
              : 'Loading your spending summary…'}
          </p>
        </div>

        <div className="header-actions">
          <div className="segmented" role="tablist" aria-label="Time period">
            {PERIOD_OPTIONS.map((opt) => (
              <button
                key={opt.key}
                id={`period-${opt.key}`}
                type="button"
                role="tab"
                aria-selected={period === opt.key}
                className={`segmented-btn ${period === opt.key ? 'active' : ''}`}
                onClick={() => onChangePeriod(opt.key)}
              >
                {opt.label}
              </button>
            ))}
          </div>
        </div>
      </div>

      {loading || !summary ? (
        <div className="card" style={{ padding: 40, textAlign: 'center', color: 'var(--ink-muted)' }}>
          Loading spending summary…
        </div>
      ) : (
        <div className="overview-grid">
          {/* Hero Total Spend Card */}
          <div className="card hero-card">
            <div className="hero-top">
              <div>
                <div className="hero-label">Total Expenditure (Excl. Transfers)</div>
                <div className="hero-amount tabular">{formatCurrency(summary.total_spend)}</div>
                {summary.delta_percent !== null && (
                  <div
                    className={`delta-badge ${
                      summary.delta_percent > 1
                        ? 'delta-up'
                        : summary.delta_percent < -1
                          ? 'delta-down'
                          : 'delta-flat'
                    }`}
                  >
                    {summary.delta_percent > 0 ? (
                      <ArrowUpRight size={14} />
                    ) : (
                      <ArrowDownRight size={14} />
                    )}
                    <span className="tabular">
                      {summary.delta_percent > 0 ? '+' : ''}
                      {summary.delta_percent}% vs prior period
                    </span>
                  </div>
                )}
              </div>

              <div className="segmented" role="tablist" aria-label="Account type filter">
                <button
                  type="button"
                  className={`segmented-btn ${accountScope === 'all' ? 'active' : ''}`}
                  onClick={() => onChangeScope('all')}
                >
                  All
                </button>
                <button
                  type="button"
                  className={`segmented-btn ${accountScope === 'credit' ? 'active' : ''}`}
                  onClick={() => onChangeScope('credit')}
                >
                  Credit Cards
                </button>
                <button
                  type="button"
                  className={`segmented-btn ${accountScope === 'depository' ? 'active' : ''}`}
                  onClick={() => onChangeScope('depository')}
                >
                  Checking
                </button>
              </div>
            </div>

            <div className="split-row">
              <div className="split-stat">
                <span className="split-stat-label">
                  <span className="split-dot" style={{ background: 'var(--credit-color)' }} />
                  Credit Cards
                </span>
                <span className="split-stat-val tabular">
                  {formatCurrency(summary.credit_card_spend)}
                </span>
              </div>
              <div className="split-stat">
                <span className="split-stat-label">
                  <span className="split-dot" style={{ background: 'var(--checking-color)' }} />
                  Checking (ACH / Zelle / Venmo / Checks)
                </span>
                <span className="split-stat-val tabular">
                  {formatCurrency(summary.checking_spend)}
                </span>
              </div>
            </div>
          </div>

          <div className="overview-two-col">
            {/* Category Breakdown Card */}
            <div className="card">
              <div className="card-header">
                <h2 className="card-title">Expenditure by Category</h2>
                <span className="card-meta">Tap a category to inspect</span>
              </div>

              {summary.by_category.length === 0 ? (
                <p className="card-meta" style={{ padding: '20px 0', textAlign: 'center' }}>
                  No expenses in this period.
                </p>
              ) : (
                <div className="category-summary-layout">
                  <DonutChart
                    items={summary.by_category}
                    total={summary.total_spend}
                    activeCategoryId={hoveredCatId}
                    onHoverCategory={setHoveredCatId}
                    onSelectCategory={onDrillToCategory}
                  />

                  <div className="cat-list">
                    {summary.by_category.map((cat) => (
                      <button
                        key={cat.category_id}
                        id={`summary-cat-${cat.category_id}`}
                        type="button"
                        className={`cat-row ${hoveredCatId === cat.category_id ? 'highlighted' : ''}`}
                        onMouseEnter={() => setHoveredCatId(cat.category_id)}
                        onMouseLeave={() => setHoveredCatId(null)}
                        onClick={() => onDrillToCategory(cat.category_id)}
                      >
                        <div className="cat-row-top">
                          <div className="cat-name-group">
                            <span className="cat-swatch" style={{ background: cat.color }} />
                            <span className="cat-name">{cat.category_name}</span>
                            <span className="cat-count">({cat.transaction_count})</span>
                          </div>
                          <div className="cat-val-group">
                            <span className="cat-amount tabular">{formatCurrency(cat.total)}</span>
                            <span className="cat-pct tabular">{cat.percentage}%</span>
                          </div>
                        </div>
                        <div className="progress-track">
                          <div
                            className="progress-fill"
                            style={{ width: `${Math.max(cat.percentage, 2)}%`, background: cat.color }}
                          />
                        </div>
                      </button>
                    ))}
                  </div>
                </div>
              )}
            </div>

            {/* Right Column: Account Breakdown + 6-Month Trend */}
            <div style={{ display: 'flex', flexDirection: 'column', gap: 18 }}>
              <div className="card">
                <div className="card-header">
                  <h2 className="card-title">By Card & Checking Account</h2>
                  <span className="card-meta">{summary.by_account.length} active</span>
                </div>

                {summary.by_account.length === 0 ? (
                  <p className="card-meta" style={{ padding: '12px 0' }}>
                    No account activity in this range.
                  </p>
                ) : (
                  <div className="cat-list">
                    {summary.by_account.map((acc) => (
                      <button
                        key={acc.account_id}
                        type="button"
                        className="cat-row"
                        onClick={() => onDrillToAccount(acc.account_id)}
                      >
                        <div className="cat-row-top">
                          <div className="cat-name-group">
                            {acc.account_type === 'credit' ? (
                              <CreditCard size={15} color="var(--credit-color)" />
                            ) : (
                              <Landmark size={15} color="var(--checking-color)" />
                            )}
                            <div>
                              <div className="cat-name">{acc.account_name}</div>
                              <div className="cat-count">
                                {acc.account_type === 'credit' ? 'Credit' : 'Checking'} ••••{' '}
                                {acc.account_mask}
                              </div>
                            </div>
                          </div>
                          <div className="cat-val-group">
                            <span className="cat-amount tabular">{formatCurrency(acc.total)}</span>
                            <ChevronRight size={15} color="var(--ink-muted)" />
                          </div>
                        </div>
                        <div className="progress-track">
                          <div
                            className="progress-fill"
                            style={{
                              width: `${Math.max(acc.percentage, 2)}%`,
                              background:
                                acc.account_type === 'credit'
                                  ? 'var(--credit-color)'
                                  : 'var(--checking-color)',
                            }}
                          />
                        </div>
                      </button>
                    ))}
                  </div>
                )}
              </div>

              <div className="card">
                <div className="card-header">
                  <h2 className="card-title">6-Month Spending Trend</h2>
                  <span className="card-meta">Monthly total</span>
                </div>
                <MonthlyBarChart items={summary.monthly_trend} />
              </div>
            </div>
          </div>
        </div>
      )}
    </section>
  );
}
