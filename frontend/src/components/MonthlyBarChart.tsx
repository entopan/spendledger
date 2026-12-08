import type { MonthlyTrendItem } from '../types/finance';

interface MonthlyBarChartProps {
  items: MonthlyTrendItem[];
}

function formatCompact(amount: number): string {
  if (amount <= 0) return '$0';
  if (amount >= 1000) return `$${(amount / 1000).toFixed(1)}k`;
  return `$${Math.round(amount)}`;
}

export function MonthlyBarChart({ items }: MonthlyBarChartProps) {
  const maxVal = Math.max(...items.map((i) => i.total), 1);

  return (
    <div>
      <div className="bar-chart-grid" role="img" aria-label="6-month spending trend">
        {items.map((item) => {
          const totalPct = item.total > 0 ? Math.max(6, (item.total / maxVal) * 100) : 2;
          const creditShare = item.total > 0 ? (item.credit_total / item.total) * 100 : 0;
          const checkingShare = item.total > 0 ? (item.checking_total / item.total) * 100 : 0;

          return (
            <div
              key={item.month}
              className="bar-col"
              title={`${item.month}: $${item.total.toFixed(2)} (Credit $${item.credit_total.toFixed(2)}, Checking $${item.checking_total.toFixed(2)})`}
            >
              <span className="bar-amount-top tabular">{formatCompact(item.total)}</span>
              <div className="bar-stack" style={{ height: `${totalPct}%` }}>
                {creditShare > 0 && (
                  <div className="bar-seg-credit" style={{ height: `${creditShare}%` }} />
                )}
                {checkingShare > 0 && (
                  <div className="bar-seg-checking" style={{ height: `${checkingShare}%` }} />
                )}
              </div>
              <span className="bar-month-label">{item.label}</span>
            </div>
          );
        })}
      </div>

      <div className="legend-row" style={{ marginTop: 14 }}>
        <span className="legend-item">
          <span className="split-dot" style={{ background: 'var(--credit-color)' }} />
          Credit Cards
        </span>
        <span className="legend-item">
          <span className="split-dot" style={{ background: 'var(--checking-color)' }} />
          Checking (ACH / Zelle / Venmo / Checks)
        </span>
      </div>
    </div>
  );
}
