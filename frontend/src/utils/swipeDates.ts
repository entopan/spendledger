import type { ReviewPreferences, SwipeDatePreset } from '../types/finance';

export const DEFAULT_REVIEW_PREFERENCES: ReviewPreferences = {
  swipe_date_preset: 'all',
  swipe_start_date: null,
  swipe_end_date: null,
  swipe_max_confidence: 99,
  swipe_sort_by: 'confidence',
  swipe_hide_pending: false,
};

export const SWIPE_DATE_PRESETS: {
  key: Exclude<SwipeDatePreset, 'custom'>;
  label: string;
}[] = [
  { key: 'all', label: 'All Time' },
  { key: 'this_month', label: 'This Month' },
  { key: 'last_30_days', label: 'Last 30d' },
  { key: 'last_90_days', label: 'Last 90d' },
  { key: 'ytd', label: 'YTD' },
];

export function formatLocalIsoDate(d: Date): string {
  const y = d.getFullYear();
  const m = String(d.getMonth() + 1).padStart(2, '0');
  const day = String(d.getDate()).padStart(2, '0');
  return `${y}-${m}-${day}`;
}

export function resolveSwipeDateWindow(
  prefs: Pick<ReviewPreferences, 'swipe_date_preset' | 'swipe_start_date' | 'swipe_end_date'>
): { startDate: string; endDate: string } {
  const preset = prefs.swipe_date_preset;
  if (preset === 'all') {
    return { startDate: '', endDate: '' };
  }
  if (preset === 'custom') {
    return {
      startDate: prefs.swipe_start_date ?? '',
      endDate: prefs.swipe_end_date ?? '',
    };
  }

  const today = new Date();
  const y = today.getFullYear();
  const m = today.getMonth();

  if (preset === 'this_month') {
    return { startDate: formatLocalIsoDate(new Date(y, m, 1)), endDate: '' };
  }
  if (preset === 'last_30_days') {
    const start = new Date(today);
    start.setDate(start.getDate() - 29);
    return { startDate: formatLocalIsoDate(start), endDate: '' };
  }
  if (preset === 'last_90_days') {
    const start = new Date(today);
    start.setDate(start.getDate() - 89);
    return { startDate: formatLocalIsoDate(start), endDate: '' };
  }
  // ytd
  return { startDate: formatLocalIsoDate(new Date(y, 0, 1)), endDate: '' };
}

export function formatSwipeDateRangeLabel(startDate: string, endDate: string): string {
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
  return 'All history';
}

export function formatSwipeCardDate(isoDate: string): string {
  const [y, m, d] = isoDate.split('-').map(Number);
  const dt = new Date(y, m - 1, d);
  const currentYear = new Date().getFullYear();
  return dt.toLocaleDateString('en-US', {
    month: 'short',
    day: 'numeric',
    ...(y !== currentYear ? { year: 'numeric' } : {}),
  });
}
