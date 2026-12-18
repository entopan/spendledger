import { formatCurrency } from '../api/client';
import type { CategorySummaryItem } from '../types/finance';

interface DonutChartProps {
  items: CategorySummaryItem[];
  total: number;
  activeCategoryId: string | null;
  onHoverCategory: (id: string | null) => void;
  onSelectCategory: (id: string) => void;
  totalLabel?: string;
  ariaLabel?: string;
  amountPrefix?: string;
}

export function DonutChart({
  items,
  total,
  activeCategoryId,
  onHoverCategory,
  onSelectCategory,
  totalLabel = 'Total Spend',
  ariaLabel = 'Spending breakdown by category',
  amountPrefix = '',
}: DonutChartProps) {
  const size = 196;
  const strokeWidth = 24;
  const radius = (size - strokeWidth) / 2;
  const circumference = 2 * Math.PI * radius;

  const activeItem = items.find((i) => i.category_id === activeCategoryId) ?? null;
  const sliceTotal = items.reduce((sum, item) => sum + Math.max(0, item.total), 0);

  let cumulativeFraction = 0;

  return (
    <div className="donut-wrap">
      <svg
        width={size}
        height={size}
        viewBox={`0 0 ${size} ${size}`}
        role="img"
        aria-label={ariaLabel}
      >
        <circle
          cx={size / 2}
          cy={size / 2}
          r={radius}
          fill="none"
          stroke="var(--bg-subtle)"
          strokeWidth={strokeWidth}
        />
        {sliceTotal > 0 &&
          items.map((item) => {
            const fraction = Math.max(0, item.total) / sliceTotal;
            const gap = items.length > 1 ? 2.5 : 0;
            const segLen = Math.max(0, fraction * circumference - gap);
            const dashArray = `${segLen} ${circumference - segLen}`;
            const offset = -cumulativeFraction * circumference;
            cumulativeFraction += fraction;

            const isActive = activeCategoryId === item.category_id;
            const isDimmed = activeCategoryId !== null && !isActive;

            return (
              <circle
                key={item.category_id}
                cx={size / 2}
                cy={size / 2}
                r={radius}
                fill="none"
                stroke={item.color}
                strokeWidth={isActive ? strokeWidth + 3 : strokeWidth}
                strokeDasharray={dashArray}
                strokeDashoffset={offset}
                strokeLinecap="butt"
                transform={`rotate(-90 ${size / 2} ${size / 2})`}
                style={{
                  cursor: 'pointer',
                  opacity: isDimmed ? 0.38 : 1,
                  transition: 'opacity 0.16s ease, stroke-width 0.16s ease',
                }}
                onMouseEnter={() => onHoverCategory(item.category_id)}
                onMouseLeave={() => onHoverCategory(null)}
                onClick={() => onSelectCategory(item.category_id)}
              />
            );
          })}
      </svg>

      <div className="donut-center">
        <span className="donut-center-label">
          {activeItem ? activeItem.category_name : totalLabel}
        </span>
        <span className="donut-center-val tabular">
          {`${amountPrefix && (activeItem ? activeItem.total : total) > 0 ? amountPrefix : ''}${formatCurrency(activeItem ? activeItem.total : total)}`}
        </span>
      </div>
    </div>
  );
}
