/** Shared local-timezone ISO date and human-readable range formatting helpers. */

export function formatLocalIsoDate(d: Date): string {
  const y = d.getFullYear();
  const m = String(d.getMonth() + 1).padStart(2, '0');
  const day = String(d.getDate()).padStart(2, '0');
  return `${y}-${m}-${day}`;
}

export function getTodayLocalIso(): string {
  return formatLocalIsoDate(new Date());
}

export function getCurrentMonthStartIso(): string {
  const now = new Date();
  return formatLocalIsoDate(new Date(now.getFullYear(), now.getMonth(), 1));
}

export function getCurrentYearStartIso(): string {
  const now = new Date();
  return formatLocalIsoDate(new Date(now.getFullYear(), 0, 1));
}

export function formatReadableDateRange(startDate: string, endDate: string): string {
  const fmt = (iso: string, includeYear: boolean) => {
    const [y, m, d] = iso.split('-').map(Number);
    if (!y || !m || !d) return iso;
    const dt = new Date(y, m - 1, d);
    return dt.toLocaleDateString('en-US', {
      month: 'short',
      day: 'numeric',
      ...(includeYear ? { year: 'numeric' } : {}),
    });
  };
  if (startDate && endDate) {
    if (startDate === endDate) return fmt(startDate, true);
    const sameYear = startDate.slice(0, 4) === endDate.slice(0, 4);
    return `${fmt(startDate, !sameYear)} – ${fmt(endDate, true)}`;
  }
  if (startDate) return `From ${fmt(startDate, true)}`;
  if (endDate) return `Through ${fmt(endDate, true)}`;
  return '';
}

export function formatTrendSpanLabel(months: { month: string; label: string }[]): string {
  if (months.length === 0) return 'Monthly total';
  const first = months[0];
  const last = months[months.length - 1];
  const firstYear = first.month.slice(0, 4);
  const lastYear = last.month.slice(0, 4);
  if (firstYear === lastYear) {
    return `${first.label} – ${last.label} ${lastYear}`;
  }
  return `${first.label} ${firstYear} – ${last.label} ${lastYear}`;
}
