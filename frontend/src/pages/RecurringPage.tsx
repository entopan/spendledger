import {
  AlertTriangle,
  ArrowDownRight,
  ArrowUpRight,
  CalendarClock,
  ChevronDown,
  ChevronUp,
  EyeOff,
  ExternalLink,
  Plus,
  Repeat,
  RotateCcw,
  TrendingUp,
} from 'lucide-react';
import { useCallback, useEffect, useMemo, useState } from 'react';
import { api, formatCurrency, formatShortDate } from '../api/client';
import { MerchantAvatar } from '../components/MerchantAvatar';
import type {
  Institution,
  RecurringItem,
  RecurringKind,
  RecurringSummaryResponse,
} from '../types/finance';

interface RecurringPageProps {
  institutions: Institution[];
  refreshKey: number;
  onDataLoaded?: (summary: RecurringSummaryResponse) => void;
  onDrillToMerchant: (merchantName: string) => void;
  onNotify: (message: string) => void;
  onOpenLinkModal: () => void;
}

type FilterView = 'active' | 'hikes' | 'inactive' | 'dismissed';
type SortMode = 'due_soon' | 'highest_cost';

const KIND_LABELS: Record<RecurringKind, string> = {
  subscription: 'Subscription',
  utility: 'Utility / Bill',
  housing: 'Housing',
  membership: 'Membership',
  recurring: 'Recurring',
};

const CADENCE_SHORT: Record<string, string> = {
  weekly: '/wk',
  biweekly: '/2wk',
  monthly: '/mo',
  quarterly: '/qtr',
  annual: '/yr',
};

function formatDueText(item: RecurringItem): string {
  if (item.status === 'possibly_ended' || item.status === 'dismissed') {
    return `Last billed ${formatShortDate(item.last_charged_date)}`;
  }
  if (item.days_until_next < 0) {
    const days = Math.abs(item.days_until_next);
    return `Expected ${days}d ago · ${formatShortDate(item.next_expected_date)}`;
  }
  if (item.days_until_next === 0) {
    return 'Due today';
  }
  if (item.days_until_next === 1) {
    return `Due tomorrow · ${formatShortDate(item.next_expected_date)}`;
  }
  if (item.days_until_next <= 14) {
    return `Due in ${item.days_until_next}d · ${formatShortDate(item.next_expected_date)}`;
  }
  return `Next ${formatShortDate(item.next_expected_date)}`;
}

export function RecurringPage({
  institutions,
  refreshKey,
  onDataLoaded,
  onDrillToMerchant,
  onNotify,
  onOpenLinkModal,
}: RecurringPageProps) {
  const [data, setData] = useState<RecurringSummaryResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [filterView, setFilterView] = useState<FilterView>('active');
  const [sortMode, setSortMode] = useState<SortMode>('due_soon');
  const [expandedKey, setExpandedKey] = useState<string | null>(null);
  const [busyKey, setBusyKey] = useState<string | null>(null);

  const loadRecurring = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const res = await api.getRecurring();
      setData(res);
      onDataLoaded?.(res);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Unable to load recurring bills.');
    } finally {
      setLoading(false);
    }
  }, [onDataLoaded]);

  useEffect(() => {
    void loadRecurring();
  }, [loadRecurring, refreshKey]);

  const handleOverride = async (
    item: RecurringItem,
    nextStatus: 'active' | 'dismissed' | 'auto'
  ) => {
    setBusyKey(item.merchant_key);
    try {
      const updated = await api.setRecurringOverride(item.merchant_key, nextStatus);
      setData(updated);
      onDataLoaded?.(updated);
      setExpandedKey(null);
      if (
        (filterView === 'dismissed' && updated.dismissed_items.length === 0) ||
        (filterView === 'hikes' && updated.price_increase_count === 0) ||
        (filterView === 'inactive' && updated.inactive_items.length === 0)
      ) {
        setFilterView('active');
      }
      if (nextStatus === 'dismissed') {
        onNotify(`Dismissed "${item.merchant_name}" from recurring totals.`);
      } else if (nextStatus === 'active') {
        onNotify(`Marked "${item.merchant_name}" as active recurring.`);
      } else {
        onNotify(`Restored "${item.merchant_name}" to recurring tracking.`);
      }
    } catch (err) {
      onNotify(err instanceof Error ? err.message : 'Unable to update recurring status.');
    } finally {
      setBusyKey(null);
    }
  };

  const visibleItems = useMemo(() => {
    if (!data) return [];
    let list: RecurringItem[];
    if (filterView === 'hikes') {
      list = data.items.filter((it) => it.price_increased);
    } else if (filterView === 'inactive') {
      list = data.inactive_items;
    } else if (filterView === 'dismissed') {
      list = data.dismissed_items;
    } else {
      list = data.items;
    }

    const sorted = [...list];
    if (sortMode === 'highest_cost') {
      sorted.sort((a, b) => b.monthly_cost - a.monthly_cost || a.merchant_name.localeCompare(b.merchant_name));
    } else {
      sorted.sort((a, b) => a.days_until_next - b.days_until_next || b.monthly_cost - a.monthly_cost);
    }
    return sorted;
  }, [data, filterView, sortMode]);

  const hikeItems = useMemo(
    () => (data ? data.items.filter((it) => it.price_increased) : []),
    [data]
  );

  const hasLinkedAccounts = institutions.some((inst) => inst.accounts.length > 0);

  if (loading && !data) {
    return (
      <div className="page-stack">
        <div className="page-header">
          <div>
            <h1 className="page-title">Recurring</h1>
            <p className="page-subtitle">Analyzing your synced billing cycles…</p>
          </div>
        </div>
        <div className="card skeleton-card" style={{ height: 112 }} />
        <div className="card skeleton-card" style={{ height: 220 }} />
      </div>
    );
  }

  if (!hasLinkedAccounts && (!data || (data.active_count === 0 && data.inactive_items.length === 0))) {
    return (
      <div className="page-stack">
        <div className="page-header">
          <div>
            <h1 className="page-title">Recurring</h1>
            <p className="page-subtitle">Subscriptions, utilities, rent & memberships</p>
          </div>
        </div>
        <div className="card empty-state-card">
          <div className="empty-icon">
            <Repeat size={26} />
          </div>
          <h2>Detect subscriptions & bills automatically</h2>
          <p className="muted">
            Link a credit card or checking account and SpendLedger will automatically find repeating
            subscriptions, utilities, rent, and price increases from your synced history.
          </p>
          <button type="button" className="btn btn-primary" onClick={onOpenLinkModal}>
            <Plus size={16} />
            Link Bank Account
          </button>
        </div>
      </div>
    );
  }

  return (
    <div className="page-stack">
      <div className="page-header">
        <div>
          <h1 className="page-title">Recurring</h1>
          <p className="page-subtitle">Subscriptions, utilities, rent & price changes</p>
        </div>
        <div className="segmented" role="tablist" aria-label="Sort recurring bills">
          <button
            id="recurring-sort-due"
            type="button"
            role="tab"
            aria-selected={sortMode === 'due_soon'}
            className={`segmented-btn ${sortMode === 'due_soon' ? 'active' : ''}`}
            onClick={() => setSortMode('due_soon')}
          >
            Due Soon
          </button>
          <button
            id="recurring-sort-cost"
            type="button"
            role="tab"
            aria-selected={sortMode === 'highest_cost'}
            className={`segmented-btn ${sortMode === 'highest_cost' ? 'active' : ''}`}
            onClick={() => setSortMode('highest_cost')}
          >
            Highest
          </button>
        </div>
      </div>

      {error && (
        <div className="auth-error" role="alert">
          <AlertTriangle size={16} style={{ flexShrink: 0 }} />
          <span>{error}</span>
        </div>
      )}

      {data && (
        <>
          {/* Hero KPI Strip */}
          <div className="recurring-kpi-grid">
            <div className="card recurring-kpi-card">
              <div className="recurring-kpi-label">Monthly Recurring</div>
              <div id="recurring-monthly-total" className="recurring-kpi-value tabular">
                {formatCurrency(data.monthly_total)}
                <span className="recurring-kpi-unit">/mo</span>
              </div>
              <div className="recurring-kpi-sub">
                {data.active_count} active {data.active_count === 1 ? 'bill' : 'bills'}
              </div>
            </div>

            <div className="card recurring-kpi-card">
              <div className="recurring-kpi-label">Annualized Cost</div>
              <div id="recurring-annual-total" className="recurring-kpi-value tabular">
                {formatCurrency(data.annual_total)}
                <span className="recurring-kpi-unit">/yr</span>
              </div>
              <div className="recurring-kpi-sub">
                Next 30d: <strong className="tabular">{formatCurrency(data.upcoming_30d_total)}</strong>
                {data.upcoming_count > 0 ? ` (${data.upcoming_count})` : ''}
              </div>
            </div>
          </div>

          {/* Price Increase Alert Banner */}
          {data.price_increase_count > 0 && (
            <button
              id="recurring-hike-banner"
              type="button"
              className={`recurring-alert-banner ${filterView === 'hikes' ? 'active' : ''}`}
              onClick={() => setFilterView(filterView === 'hikes' ? 'active' : 'hikes')}
            >
              <div className="recurring-alert-icon">
                <TrendingUp size={16} />
              </div>
              <div className="recurring-alert-body">
                <div className="recurring-alert-title">
                  {data.price_increase_count}{' '}
                  {data.price_increase_count === 1 ? 'price increase' : 'price increases'} detected
                </div>
                <div className="recurring-alert-desc">
                  {hikeItems
                    .slice(0, 2)
                    .map(
                      (it) =>
                        `${it.merchant_name} (+${formatCurrency(it.price_delta ?? 0)})`
                    )
                    .join(' · ')}
                  {hikeItems.length > 2 ? ` +${hikeItems.length - 2} more` : ''}
                </div>
              </div>
              <span className="recurring-alert-cta">
                {filterView === 'hikes' ? 'Show All' : 'Inspect'}
              </span>
            </button>
          )}

          {/* Filter Pills */}
          <div className="recurring-filter-row" role="tablist" aria-label="Recurring bill filter">
            <button
              id="recurring-filter-active"
              type="button"
              role="tab"
              aria-selected={filterView === 'active'}
              className={`recurring-filter-pill ${filterView === 'active' ? 'active' : ''}`}
              onClick={() => setFilterView('active')}
            >
              Active ({data.active_count})
            </button>

            {data.price_increase_count > 0 && (
              <button
                id="recurring-filter-hikes"
                type="button"
                role="tab"
                aria-selected={filterView === 'hikes'}
                className={`recurring-filter-pill recurring-pill-hike ${filterView === 'hikes' ? 'active' : ''}`}
                onClick={() => setFilterView('hikes')}
              >
                Price Hikes ({data.price_increase_count})
              </button>
            )}

            {data.inactive_items.length > 0 && (
              <button
                id="recurring-filter-inactive"
                type="button"
                role="tab"
                aria-selected={filterView === 'inactive'}
                className={`recurring-filter-pill ${filterView === 'inactive' ? 'active' : ''}`}
                onClick={() => setFilterView('inactive')}
              >
                Possibly Ended ({data.inactive_items.length})
              </button>
            )}

            {data.dismissed_items.length > 0 && (
              <button
                id="recurring-filter-dismissed"
                type="button"
                role="tab"
                aria-selected={filterView === 'dismissed'}
                className={`recurring-filter-pill ${filterView === 'dismissed' ? 'active' : ''}`}
                onClick={() => setFilterView('dismissed')}
              >
                Dismissed ({data.dismissed_items.length})
              </button>
            )}
          </div>

          {/* Recurring List */}
          {visibleItems.length === 0 ? (
            <div className="card recurring-empty-inline">
              <CalendarClock size={22} className="muted" />
              <div>
                <strong>
                  {filterView === 'hikes'
                    ? 'No price increases detected'
                    : filterView === 'inactive'
                    ? 'No ended subscriptions'
                    : filterView === 'dismissed'
                    ? 'No dismissed items'
                    : 'No repeating charges detected yet'}
                </strong>
                <p className="muted" style={{ margin: '4px 0 0', fontSize: 13 }}>
                  {filterView === 'active'
                    ? 'Subscriptions, rent, and utilities appear here automatically once at least 2 billing cycles are synced.'
                    : 'Everything looks clean in this view.'}
                </p>
              </div>
            </div>
          ) : (
            <div className="card recurring-list-card">
              {visibleItems.map((item) => {
                const isExpanded = expandedKey === item.merchant_key;
                const isBusy = busyKey === item.merchant_key;
                const cadenceShort = CADENCE_SHORT[item.cadence] || '';

                return (
                  <div
                    key={item.merchant_key}
                    className={`recurring-row ${isExpanded ? 'expanded' : ''}`}
                  >
                    <button
                      type="button"
                      className="recurring-row-trigger"
                      aria-expanded={isExpanded}
                      onClick={() =>
                        setExpandedKey(isExpanded ? null : item.merchant_key)
                      }
                    >
                      <div className="recurring-row-left">
                        <MerchantAvatar
                          name={item.merchant_name}
                          color={item.category_color}
                          muted={item.status !== 'active'}
                        />
                        <div className="recurring-row-info">
                          <div className="recurring-merchant-line">
                            <span className="recurring-merchant-name">{item.merchant_name}</span>
                            {item.price_increased && (
                              <span className="recurring-badge-hike tabular">
                                <ArrowUpRight size={11} />
                                +{formatCurrency(item.price_delta ?? 0)}
                                {item.price_delta_percent !== null
                                  ? ` (+${Math.round(item.price_delta_percent)}%)`
                                  : ''}
                              </span>
                            )}
                            {item.price_decreased && !item.price_increased && (
                              <span className="recurring-badge-drop tabular">
                                <ArrowDownRight size={11} />
                                {formatCurrency(item.price_delta ?? 0)}
                              </span>
                            )}
                          </div>
                          <div className="recurring-meta-line">
                            <span className="recurring-cadence-chip">{item.cadence_label}</span>
                            <span className="recurring-meta-text">{formatDueText(item)}</span>
                          </div>
                        </div>
                      </div>

                      <div className="recurring-row-right">
                        <div className="recurring-amount-main tabular">
                          {formatCurrency(item.latest_amount)}
                          <span className="recurring-amount-unit">{cadenceShort}</span>
                        </div>
                        <div className="recurring-amount-sub tabular">
                          {item.cadence !== 'monthly'
                            ? `${formatCurrency(item.monthly_cost)}/mo`
                            : item.is_variable
                            ? `avg ${formatCurrency(item.average_amount)}`
                            : `${formatCurrency(item.annual_cost)}/yr`}
                        </div>
                      </div>

                      <span className="recurring-chevron" aria-hidden="true">
                        {isExpanded ? <ChevronUp size={15} /> : <ChevronDown size={15} />}
                      </span>
                    </button>

                    {isExpanded && (
                      <div className="recurring-details">
                        <div className="recurring-detail-chips">
                          <span className="recurring-detail-chip">{KIND_LABELS[item.kind]}</span>
                          <span className="recurring-detail-chip">
                            <span
                              className="recurring-detail-dot"
                              style={{ background: item.category_color }}
                            />
                            {item.category_name}
                          </span>
                          <span className="recurring-detail-chip">
                            {item.account_name}
                            {item.account_mask ? ` ••${item.account_mask}` : ''}
                          </span>
                          {item.is_variable && (
                            <span className="recurring-detail-chip">Variable bill</span>
                          )}
                        </div>

                        {item.price_increased && item.previous_amount !== null && (
                          <div className="recurring-hike-callout">
                            <TrendingUp size={14} style={{ flexShrink: 0 }} />
                            <span>
                              Increased from <strong className="tabular">{formatCurrency(item.previous_amount)}</strong> to{' '}
                              <strong className="tabular">{formatCurrency(item.latest_amount)}</strong> (
                              <strong className="tabular">
                                +{formatCurrency(item.price_delta ?? 0)}
                                {item.price_delta_percent !== null
                                  ? ` / +${item.price_delta_percent}%`
                                  : ''}
                              </strong>
                              ) on {formatShortDate(item.last_charged_date)}.
                            </span>
                          </div>
                        )}

                        <div className="recurring-detail-stats">
                          <div>
                            <span className="muted">Est. monthly</span>
                            <strong className="tabular">{formatCurrency(item.monthly_cost)}</strong>
                          </div>
                          <div>
                            <span className="muted">Est. annual</span>
                            <strong className="tabular">{formatCurrency(item.annual_cost)}</strong>
                          </div>
                          <div>
                            <span className="muted">Charges tracked</span>
                            <strong className="tabular">{item.charge_count}</strong>
                          </div>
                        </div>

                        <div className="recurring-history">
                          <div className="recurring-history-label">Recent charges</div>
                          <div className="recurring-history-list">
                            {item.recent_charges.map((ch, idx) => (
                              <div key={ch.id} className="recurring-history-item">
                                <span className="muted">{formatShortDate(ch.date)}</span>
                                <span
                                  className={`tabular ${
                                    idx === 0 && item.price_increased ? 'recurring-amt-hike' : ''
                                  }`}
                                >
                                  {formatCurrency(ch.amount)}
                                </span>
                              </div>
                            ))}
                          </div>
                        </div>

                        <div className="recurring-actions">
                          <button
                            type="button"
                            className="btn btn-secondary btn-sm"
                            onClick={() => onDrillToMerchant(item.merchant_name)}
                          >
                            <ExternalLink size={13} />
                            View in Expenses
                          </button>

                          {item.status === 'dismissed' ? (
                            <button
                              type="button"
                              className="btn btn-primary btn-sm"
                              disabled={isBusy}
                              onClick={() => handleOverride(item, 'auto')}
                            >
                              <RotateCcw size={13} />
                              {isBusy ? 'Restoring…' : 'Restore'}
                            </button>
                          ) : item.status === 'possibly_ended' ? (
                            <div style={{ display: 'flex', gap: 6 }}>
                              <button
                                type="button"
                                className="btn btn-secondary btn-sm"
                                disabled={isBusy}
                                onClick={() => handleOverride(item, 'active')}
                              >
                                Keep Active
                              </button>
                              <button
                                type="button"
                                className="btn btn-ghost-danger btn-sm"
                                disabled={isBusy}
                                onClick={() => handleOverride(item, 'dismissed')}
                              >
                                <EyeOff size={13} />
                                Dismiss
                              </button>
                            </div>
                          ) : (
                            <button
                              type="button"
                              className="btn btn-ghost-danger btn-sm"
                              disabled={isBusy}
                              onClick={() => handleOverride(item, 'dismissed')}
                            >
                              <EyeOff size={13} />
                              {isBusy ? 'Updating…' : 'Not Recurring'}
                            </button>
                          )}
                        </div>
                      </div>
                    )}
                  </div>
                );
              })}
            </div>
          )}

          {filterView === 'active' && data.inactive_items.length > 0 && (
            <button
              type="button"
              className="recurring-inactive-hint"
              onClick={() => setFilterView('inactive')}
            >
              <span className="muted">
                {data.inactive_items.length} possibly ended{' '}
                {data.inactive_items.length === 1 ? 'bill' : 'bills'} excluded from totals
              </span>
              <span className="date-link-btn">View →</span>
            </button>
          )}
        </>
      )}
    </div>
  );
}
