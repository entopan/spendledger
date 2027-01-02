import { useMemo, useState } from 'react';
import {
  ArrowDownRight,
  ArrowUpRight,
  Building2,
  Calendar,
  ChevronDown,
  ChevronRight,
  Plus,
  TrendingUp,
} from 'lucide-react';
import { formatCurrency, formatSignedCurrency } from '../api/client';
import { DonutChart } from '../components/DonutChart';
import { MerchantAvatar } from '../components/MerchantAvatar';
import { MonthlyBarChart } from '../components/MonthlyBarChart';
import type {
  AccountType,
  CategorySummaryItem,
  PeriodKey,
  SummaryResponse,
} from '../types/finance';
import { formatReadableDateRange, formatTrendSpanLabel } from '../utils/dateRange';

interface OverviewPageProps {
  summary: SummaryResponse | null;
  loading: boolean;
  period: PeriodKey;
  customStartDate: string;
  customEndDate: string;
  accountScope: AccountType | 'all';
  onChangePeriod: (p: PeriodKey) => void;
  onChangeCustomRange: (startDate: string, endDate: string) => void;
  onChangeScope: (s: AccountType | 'all') => void;
  onDrillToCategory: (categoryId: string) => void;
  onDrillToAccount?: (accountId: string) => void;
  onDrillToIncome: (incomeSource?: string) => void;
  onOpenLinkModal: () => void;
}

const PERIOD_OPTIONS: { key: PeriodKey; label: string }[] = [
  { key: 'this_month', label: 'This Month' },
  { key: 'last_3_months', label: 'Last 3 Months' },
  { key: 'ytd', label: 'YTD' },
  { key: 'custom', label: 'Custom' },
];

export function OverviewPage({
  summary,
  loading,
  period,
  customStartDate,
  customEndDate,
  accountScope,
  onChangePeriod,
  onChangeCustomRange,
  onChangeScope,
  onDrillToCategory,
  onDrillToIncome,
  onOpenLinkModal,
}: OverviewPageProps) {
  const [hoveredCatId, setHoveredCatId] = useState<string | null>(null);
  const [hoveredIncomeSource, setHoveredIncomeSource] = useState<string | null>(null);
  const [spendingCategoriesOpen, setSpendingCategoriesOpen] = useState(false);
  const [incomeSourcesOpen, setIncomeSourcesOpen] = useState(false);
  const [customPickerOpen, setCustomPickerOpen] = useState(false);
  const [hasCustomizedRange, setHasCustomizedRange] = useState(false);

  const customRangeLabel = useMemo(
    () => formatReadableDateRange(customStartDate, customEndDate),
    [customStartDate, customEndDate]
  );

  const handleSelectPeriod = (nextPeriod: PeriodKey) => {
    if (nextPeriod === 'custom') {
      if (period !== 'custom') {
        if (!hasCustomizedRange && summary) {
          onChangeCustomRange(summary.start_date, summary.end_date);
        }
        onChangePeriod('custom');
        setCustomPickerOpen(true);
      } else {
        setCustomPickerOpen((open) => !open);
      }
      return;
    }
    setCustomPickerOpen(false);
    onChangePeriod(nextPeriod);
  };

  const handleStartDateChange = (value: string) => {
    setHasCustomizedRange(true);
    const nextEnd = value && customEndDate && value > customEndDate ? value : customEndDate;
    onChangeCustomRange(value, nextEnd);
  };

  const handleEndDateChange = (value: string) => {
    setHasCustomizedRange(true);
    const nextStart = value && customStartDate && value < customStartDate ? value : customStartDate;
    onChangeCustomRange(nextStart, value);
  };

  const dailyPace = useMemo(() => {
    if (!summary || summary.total_spend <= 0) return 0;
    const start = new Date(`${summary.start_date}T00:00:00`);
    const end = new Date(`${summary.end_date}T00:00:00`);
    const today = new Date();
    const effectiveEnd = end > today ? today : end;
    const days = Math.max(1, Math.floor((effectiveEnd.getTime() - start.getTime()) / 86400000) + 1);
    return summary.total_spend / days;
  }, [summary]);

  const positiveCategories = useMemo(
    () => (summary ? summary.by_category.filter((c) => c.total > 0) : []),
    [summary]
  );

  const positiveCategorySum = useMemo(
    () => positiveCategories.reduce((sum, c) => sum + c.total, 0),
    [positiveCategories]
  );

  const positiveIncomeSources = useMemo(
    () => (summary ? summary.by_income_source.filter((s) => s.total > 0) : []),
    [summary]
  );

  const positiveIncomeSum = useMemo(
    () => positiveIncomeSources.reduce((sum, s) => sum + s.total, 0),
    [positiveIncomeSources]
  );

  const incomeDonutItems: CategorySummaryItem[] = useMemo(
    () =>
      (summary?.by_income_source ?? []).map((item) => ({
        category_id: item.source,
        category_name: item.label,
        color: item.color,
        total: item.total,
        percentage: item.percentage,
        transaction_count: item.transaction_count,
      })),
    [summary]
  );

  if (!loading && summary && summary.linked_account_count === 0) {
    return (
      <section>
        <div className="page-header">
          <div>
            <h1 className="page-title">Overview</h1>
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
          <h1 className="page-title">Overview</h1>
          <p className="page-subtitle">
            {summary
              ? `${formatReadableDateRange(summary.start_date, summary.end_date)} • ${summary.transaction_count} ${summary.transaction_count === 1 ? 'expense' : 'expenses'}`
              : 'Loading your spending summary…'}
          </p>
        </div>

        <div className="header-actions">
          <div
            className="segmented overview-period-segmented"
            role="tablist"
            aria-label="Time period"
          >
            {PERIOD_OPTIONS.map((opt) => (
              <button
                key={opt.key}
                id={`period-${opt.key}`}
                type="button"
                role="tab"
                aria-selected={period === opt.key}
                aria-expanded={opt.key === 'custom' ? period === 'custom' && customPickerOpen : undefined}
                className={`segmented-btn ${period === opt.key ? 'active' : ''}`}
                onClick={() => handleSelectPeriod(opt.key)}
              >
                {opt.label}
              </button>
            ))}
          </div>
        </div>
      </div>

      {period === 'custom' && (
        <div className="date-range-bar overview-date-bar">
          {customPickerOpen ? (
            <div className="date-custom-grid date-custom-grid-solo">
              <label className="date-field">
                <span className="date-field-label">From</span>
                <input
                  id="overview-start-date"
                  type="date"
                  className="input date-input tabular"
                  value={customStartDate}
                  max={customEndDate || undefined}
                  onChange={(e) => handleStartDateChange(e.target.value)}
                />
              </label>
              <label className="date-field">
                <span className="date-field-label">To</span>
                <input
                  id="overview-end-date"
                  type="date"
                  className="input date-input tabular"
                  value={customEndDate}
                  min={customStartDate || undefined}
                  onChange={(e) => handleEndDateChange(e.target.value)}
                />
              </label>
              <div className="date-custom-footer">
                <span className="tabular">
                  {customRangeLabel || 'Pick a start and/or end date'}
                </span>
                <div className="date-active-actions">
                  <button
                    id="overview-custom-done-btn"
                    type="button"
                    className="date-link-btn"
                    onClick={() => setCustomPickerOpen(false)}
                  >
                    Done
                  </button>
                </div>
              </div>
            </div>
          ) : (
            <div className="date-active-row date-active-row-solo">
              <span className="date-active-label tabular">
                <Calendar size={14} aria-hidden="true" />
                {customRangeLabel || 'Select a custom range'}
              </span>
              <span className="date-active-actions">
                <button
                  id="overview-edit-custom-dates-btn"
                  type="button"
                  className="date-link-btn"
                  onClick={() => setCustomPickerOpen(true)}
                >
                  Edit
                </button>
              </span>
            </div>
          )}
        </div>
      )}

      {!summary ? (
        <div className="card" style={{ padding: 40, textAlign: 'center', color: 'var(--ink-muted)' }}>
          Loading spending summary…
        </div>
      ) : (
        <div className={`overview-grid ${loading ? 'is-refetching' : ''}`}>
          {/* Hero Total Spending Card (with collapsible By Category inside) */}
          <div className="card hero-card" id="overview-spending-card">
            <div className="hero-top">
              <div>
                <div className="hero-label">Total Spending</div>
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
                  Credit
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

            {/* Apple Card style stacked category bar */}
            {positiveCategorySum > 0 && (
              <div className="hero-category-bar" aria-label="Category spend distribution">
                {positiveCategories.map((cat) => {
                  const pct = (cat.total / positiveCategorySum) * 100;
                  const dimmed = hoveredCatId !== null && hoveredCatId !== cat.category_id;
                  return (
                    <button
                      key={cat.category_id}
                      type="button"
                      className="hero-category-seg"
                      title={`${cat.category_name}: ${formatCurrency(cat.total)} (${cat.percentage}%)`}
                      style={{
                        width: `${Math.max(pct, 2)}%`,
                        background: cat.color,
                        opacity: dimmed ? 0.35 : 1,
                      }}
                      onMouseEnter={() => setHoveredCatId(cat.category_id)}
                      onMouseLeave={() => setHoveredCatId(null)}
                      onClick={() => onDrillToCategory(cat.category_id)}
                    />
                  );
                })}
              </div>
            )}

            <div className="split-row">
              <div className="split-stat">
                <span className="split-stat-label">
                  <span className="split-dot" style={{ background: 'var(--credit-color)' }} />
                  Credit
                </span>
                <span className="split-stat-val tabular">
                  {formatCurrency(summary.credit_card_spend)}
                </span>
              </div>
              <div className="split-stat">
                <span className="split-stat-label">
                  <span className="split-dot" style={{ background: 'var(--checking-color)' }} />
                  Checking
                </span>
                <span className="split-stat-val tabular">
                  {formatCurrency(summary.checking_spend)}
                </span>
              </div>
              <div className="split-stat">
                <span className="split-stat-label">Daily Pace</span>
                <span className="split-stat-val tabular">
                  {formatCurrency(dailyPace)}
                  <span className="split-stat-unit">/d</span>
                </span>
              </div>
            </div>

            {/* Collapsible By Category Trigger */}
            <div className="card-disclosure">
              <button
                id="toggle-spending-categories-btn"
                type="button"
                className="card-disclosure-btn"
                aria-expanded={spendingCategoriesOpen}
                aria-controls="spending-by-category-panel"
                onClick={() => setSpendingCategoriesOpen((open) => !open)}
              >
                <span className="card-disclosure-left">
                  <span className="card-disclosure-title">By Category</span>
                  <span className="card-disclosure-meta tabular">
                    {summary.by_category.length === 0
                      ? 'No expenses'
                      : `${summary.by_category.length} ${
                          summary.by_category.length === 1 ? 'category' : 'categories'
                        }`}
                  </span>
                  {!spendingCategoriesOpen && positiveCategories.length > 0 && (
                    <span className="disclosure-dots" aria-hidden="true">
                      {positiveCategories.slice(0, 5).map((cat) => (
                        <span
                          key={cat.category_id}
                          className="disclosure-dot"
                          style={{ background: cat.color }}
                        />
                      ))}
                    </span>
                  )}
                </span>
                <span className="card-disclosure-right">
                  <span className="card-disclosure-action">
                    {spendingCategoriesOpen ? 'Hide' : 'Show'}
                  </span>
                  <ChevronDown
                    size={16}
                    className={`disclosure-chevron ${spendingCategoriesOpen ? 'open' : ''}`}
                  />
                </span>
              </button>

              {spendingCategoriesOpen && (
                <div id="spending-by-category-panel" className="card-disclosure-body">
                  <div className="disclosure-body-subhead">
                    <span className="card-meta">Tap any category to filter expenses</span>
                  </div>
                  {summary.by_category.length === 0 ? (
                    <p className="card-meta" style={{ padding: '14px 0 4px', textAlign: 'center' }}>
                      No expenses in this period.
                    </p>
                  ) : (
                    <div className="category-summary-layout">
                      <DonutChart
                        items={summary.by_category}
                        total={summary.total_spend}
                        totalLabel="Total Spend"
                        ariaLabel="Spending breakdown by category"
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
                                <MerchantAvatar
                                  name={cat.category_name}
                                  color={cat.color}
                                  size="sm"
                                />
                                <span className="cat-name">{cat.category_name}</span>
                                <span className="cat-count tabular">{cat.transaction_count}</span>
                              </div>
                              <div className="cat-val-group">
                                <span className="cat-amount tabular">
                                  {formatCurrency(cat.total)}
                                </span>
                                <span className="cat-pct tabular">{cat.percentage}%</span>
                              </div>
                            </div>
                            <div className="progress-track">
                              <div
                                className="progress-fill"
                                style={{
                                  width: `${Math.max(cat.percentage, 2)}%`,
                                  background: cat.color,
                                }}
                              />
                            </div>
                          </button>
                        ))}
                      </div>
                    </div>
                  )}
                </div>
              )}
            </div>
          </div>

          {/* Hero Total Income Card (with collapsible By Source inside) */}
          <div className="card hero-card income-summary-card" id="overview-income-card">
            <div className="hero-top">
              <div>
                <div className="hero-label income-hero-label">
                  <span className="income-label-icon" aria-hidden="true">
                    <TrendingUp size={13} />
                  </span>
                  <span>Total Income</span>
                </div>
                <div
                  className={`hero-amount tabular ${
                    summary.total_income > 0 ? 'income-val-pos' : ''
                  }`}
                >
                  {summary.total_income > 0
                    ? `+${formatCurrency(summary.total_income)}`
                    : formatCurrency(0)}
                </div>
                {summary.income_delta_percent !== null && (
                  <div
                    className={`delta-badge ${
                      summary.income_delta_percent > 1
                        ? 'delta-down'
                        : summary.income_delta_percent < -1
                          ? 'delta-up'
                          : 'delta-flat'
                    }`}
                  >
                    {summary.income_delta_percent > 0 ? (
                      <ArrowUpRight size={14} />
                    ) : (
                      <ArrowDownRight size={14} />
                    )}
                    <span className="tabular">
                      {summary.income_delta_percent > 0 ? '+' : ''}
                      {summary.income_delta_percent}% vs prior period
                    </span>
                  </div>
                )}
              </div>

              <button
                id="overview-view-income-btn"
                type="button"
                className="income-view-btn"
                onClick={() => onDrillToIncome()}
              >
                <span>View Income</span>
                <ChevronRight size={14} />
              </button>
            </div>

            {/* Stacked income source color bar */}
            {positiveIncomeSum > 0 && (
              <div className="hero-category-bar" aria-label="Income source distribution">
                {positiveIncomeSources.map((src) => {
                  const pct = (src.total / positiveIncomeSum) * 100;
                  const dimmed =
                    hoveredIncomeSource !== null && hoveredIncomeSource !== src.source;
                  return (
                    <button
                      key={src.source}
                      type="button"
                      className="hero-category-seg"
                      title={`${src.label}: +${formatCurrency(src.total)} (${src.percentage}%)`}
                      style={{
                        width: `${Math.max(pct, 2)}%`,
                        background: src.color,
                        opacity: dimmed ? 0.35 : 1,
                      }}
                      onMouseEnter={() => setHoveredIncomeSource(src.source)}
                      onMouseLeave={() => setHoveredIncomeSource(null)}
                      onClick={() => onDrillToIncome(src.source)}
                    />
                  );
                })}
              </div>
            )}

            <div className="split-row">
              <div className="split-stat">
                <span className="split-stat-label">Net Cash Flow</span>
                <span
                  className={`split-stat-val tabular ${
                    summary.net_cash_flow > 0
                      ? 'income-val-pos'
                      : summary.net_cash_flow < 0
                        ? 'income-val-neg'
                        : ''
                  }`}
                >
                  {formatSignedCurrency(summary.net_cash_flow)}
                </span>
              </div>
              <div className="split-stat">
                <span className="split-stat-label">Saved</span>
                <span className="split-stat-val tabular">
                  {summary.savings_rate !== null ? `${summary.savings_rate}%` : '—'}
                </span>
              </div>
              <div
                className="split-stat"
                title="Internal transfers are excluded from income by default"
              >
                <span className="split-stat-label">Deposits</span>
                <span className="split-stat-val tabular">{summary.income_count}</span>
              </div>
            </div>

            {/* Collapsible By Source Trigger */}
            <div className="card-disclosure">
              <button
                id="toggle-income-sources-btn"
                type="button"
                className="card-disclosure-btn"
                aria-expanded={incomeSourcesOpen}
                aria-controls="income-by-source-panel"
                onClick={() => setIncomeSourcesOpen((open) => !open)}
              >
                <span className="card-disclosure-left">
                  <span className="card-disclosure-title">By Source</span>
                  <span className="card-disclosure-meta tabular">
                    {summary.by_income_source.length === 0
                      ? 'No income labeled'
                      : `${summary.by_income_source.length} ${
                          summary.by_income_source.length === 1 ? 'source' : 'sources'
                        }`}
                  </span>
                  {!incomeSourcesOpen && positiveIncomeSources.length > 0 && (
                    <span className="disclosure-dots" aria-hidden="true">
                      {positiveIncomeSources.slice(0, 5).map((src) => (
                        <span
                          key={src.source}
                          className="disclosure-dot"
                          style={{ background: src.color }}
                        />
                      ))}
                    </span>
                  )}
                </span>
                <span className="card-disclosure-right">
                  <span className="card-disclosure-action">
                    {incomeSourcesOpen ? 'Hide' : 'Show'}
                  </span>
                  <ChevronDown
                    size={16}
                    className={`disclosure-chevron ${incomeSourcesOpen ? 'open' : ''}`}
                  />
                </span>
              </button>

              {incomeSourcesOpen && (
                <div id="income-by-source-panel" className="card-disclosure-body">
                  <div className="disclosure-body-subhead">
                    <span className="card-meta">
                      Internal transfers excluded • Tap any source to filter
                    </span>
                  </div>
                  {summary.by_income_source.length === 0 ? (
                    <div className="income-empty-hint" style={{ padding: '10px 0 4px' }}>
                      No income labeled in this period yet. Tap any deposit in Expenses to label it
                      as income.
                    </div>
                  ) : (
                    <div className="category-summary-layout">
                      <DonutChart
                        items={incomeDonutItems}
                        total={summary.total_income}
                        totalLabel="Total Income"
                        ariaLabel="Income breakdown by source"
                        amountPrefix="+"
                        activeCategoryId={hoveredIncomeSource}
                        onHoverCategory={setHoveredIncomeSource}
                        onSelectCategory={(src) => onDrillToIncome(src)}
                      />

                      <div className="cat-list">
                        {summary.by_income_source.map((item) => (
                          <button
                            key={item.source}
                            id={`overview-income-source-${item.source}`}
                            type="button"
                            className={`cat-row ${
                              hoveredIncomeSource === item.source ? 'highlighted' : ''
                            }`}
                            onMouseEnter={() => setHoveredIncomeSource(item.source)}
                            onMouseLeave={() => setHoveredIncomeSource(null)}
                            onClick={() => onDrillToIncome(item.source)}
                          >
                            <div className="cat-row-top">
                              <div className="cat-name-group">
                                <MerchantAvatar
                                  name={item.label}
                                  color={item.color}
                                  size="sm"
                                />
                                <span className="cat-name">{item.label}</span>
                                <span className="cat-count tabular">
                                  {item.transaction_count}
                                </span>
                              </div>
                              <div className="cat-val-group">
                                <span className="cat-amount tabular income-val-pos">
                                  +{formatCurrency(item.total)}
                                </span>
                                <span className="cat-pct tabular">{item.percentage}%</span>
                              </div>
                            </div>
                            <div className="progress-track">
                              <div
                                className="progress-fill"
                                style={{
                                  width: `${Math.max(item.percentage, 2)}%`,
                                  background: item.color,
                                }}
                              />
                            </div>
                          </button>
                        ))}
                      </div>
                    </div>
                  )}
                </div>
              )}
            </div>
          </div>

          {/* 6-Month Spending Trend */}
          <div className="card">
            <div className="card-header">
              <h2 className="card-title">6-Month Trend</h2>
              <span className="card-meta">
                {period === 'custom'
                  ? formatTrendSpanLabel(summary.monthly_trend)
                  : 'Monthly total'}
              </span>
            </div>
            <MonthlyBarChart items={summary.monthly_trend} />
          </div>
        </div>
      )}
    </section>
  );
}

