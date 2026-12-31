import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  ArrowDown,
  ArrowLeft,
  ArrowRight,
  Building2,
  Calendar,
  Check,
  CheckCircle2,
  CreditCard,
  Landmark,
  Layers,
  Plus,
  RotateCcw,
  SkipForward,
  SlidersHorizontal,
  StickyNote,
  TrendingUp,
} from 'lucide-react';
import { api, formatCurrency } from '../api/client';
import type {
  Institution,
  RecoverSwipeResponse,
  ReviewCard,
  ReviewPreferences,
  SwipeDatePreset,
  SwipeDirection,
  SwipeResponse,
  SwipeSortBy,
} from '../types/finance';
import {
  formatSwipeCardDate,
  formatSwipeDateRangeLabel,
  resolveSwipeDateWindow,
  SWIPE_DATE_PRESETS,
} from '../utils/swipeDates';

interface ReviewPageProps {
  institutions: Institution[];
  refreshKey: number;
  preferences: ReviewPreferences;
  onUpdatePreferences: (next: ReviewPreferences) => void;
  onBadgeCountChange: (count: number) => void;
  onSwiped: (res: SwipeResponse) => void;
  onRecovered: (res: RecoverSwipeResponse) => void;
  onToast: (message: string) => void;
  onOpenLinkModal: () => void;
}

const DRAG_THRESHOLD_X = 85;
const DRAG_THRESHOLD_Y = 75;
const QUEUE_BATCH_LIMIT = 40;
const REFILL_LOW_WATERMARK = 10;

const SORT_LABELS: Record<SwipeSortBy, string> = {
  confidence: 'Lowest reliability',
  date_desc: 'Newest first',
  amount_desc: 'Largest amount',
};

function confidenceTone(score: number): 'low' | 'mid' | 'high' {
  if (score < 50) return 'low';
  if (score < 80) return 'mid';
  return 'high';
}

function normalizeLabel(text: string): string {
  return text.trim().toLowerCase().replace(/\s+/g, ' ');
}

export function ReviewPage({
  institutions,
  refreshKey,
  preferences,
  onUpdatePreferences,
  onBadgeCountChange,
  onSwiped,
  onRecovered,
  onToast,
  onOpenLinkModal,
}: ReviewPageProps) {
  const [accountId, setAccountId] = useState('');
  const [skippedInFilter, setSkippedInFilter] = useState(0);
  const [customDateOpen, setCustomDateOpen] = useState(false);
  const [mobileFiltersOpen, setMobileFiltersOpen] = useState(false);

  const [cards, setCards] = useState<ReviewCard[]>([]);
  const [totalUnverified, setTotalUnverified] = useState(0);
  const [canRecover, setCanRecover] = useState(false);
  const [recoverableCount, setRecoverableCount] = useState(0);
  const [sessionReviewed, setSessionReviewed] = useState(0);
  const [loading, setLoading] = useState(true);
  const [submitting, setSubmitting] = useState(false);

  // Per-card override for same-merchant bulk confirmation & rule creation.
  const [bulkOverride, setBulkOverride] = useState<{ txId: string; value: boolean } | null>(null);

  // Drag / fly-out / re-enter animation state
  const [drag, setDrag] = useState({ x: 0, y: 0, active: false });
  const [flyDir, setFlyDir] = useState<SwipeDirection | 'skip' | null>(null);
  const [reenterTick, setReenterTick] = useState(0);
  const startRef = useRef<{ x: number; y: number; pointerId: number } | null>(null);
  const requestIdRef = useRef(0);
  const refillingRef = useRef(false);

  const allAccounts = useMemo(
    () =>
      institutions.flatMap((inst) =>
        inst.accounts.map((acc) => ({
          id: acc.id,
          label: `${inst.name} · ${acc.name} ••${acc.mask}`,
        }))
      ),
    [institutions]
  );

  const effectiveAccountId = useMemo(
    () => (accountId && allAccounts.some((a) => a.id === accountId) ? accountId : ''),
    [accountId, allAccounts]
  );

  const { startDate, endDate } = useMemo(
    () => resolveSwipeDateWindow(preferences),
    [preferences]
  );

  const maxConfidence = preferences.swipe_max_confidence;
  const sortBy = preferences.swipe_sort_by;
  const hidePending = preferences.swipe_hide_pending;
  const datePreset = preferences.swipe_date_preset;

  const activeFilterParams = useMemo(
    () => ({
      max_confidence: maxConfidence,
      start_date: startDate || undefined,
      end_date: endDate || undefined,
      sort_by: sortBy,
      account_id: effectiveAccountId || undefined,
      hide_pending: hidePending,
    }),
    [maxConfidence, startDate, endDate, sortBy, effectiveAccountId, hidePending]
  );

  // Track latest skipped IDs in a ref (updated inside handlers) so skipping does not trigger full reloads.
  const skippedIdsRef = useRef<string[]>([]);

  const loadQueue = useCallback(
    async (opts?: { silent?: boolean; overrideExcludeIds?: string[] }) => {
      const reqId = ++requestIdRef.current;
      if (!opts?.silent) setLoading(true);
      const excludeList = opts?.overrideExcludeIds ?? skippedIdsRef.current;
      try {
        const res = await api.getReviewQueue({
          ...activeFilterParams,
          exclude_ids: excludeList,
          limit: QUEUE_BATCH_LIMIT,
        });
        if (reqId !== requestIdRef.current) return;
        setCards(res.items);
        setTotalUnverified(res.total_unverified);
        setSkippedInFilter(res.skipped_in_filter);
        setCanRecover(res.can_recover);
        setRecoverableCount(res.recoverable_count);
        onBadgeCountChange(res.badge_unverified);
      } catch (err) {
        if (reqId === requestIdRef.current) {
          onToast(err instanceof Error ? err.message : 'Failed to load review queue.');
        }
      } finally {
        if (!opts?.silent && reqId === requestIdRef.current) {
          setLoading(false);
        }
      }
    },
    [activeFilterParams, onBadgeCountChange, onToast]
  );

  useEffect(() => {
    void loadQueue();
  }, [loadQueue, refreshKey]);

  // Silently top up buffered cards when running low without disturbing the active card.
  const refillInBackground = useCallback(
    async (currentExcludeIds: string[]) => {
      if (refillingRef.current) return;
      refillingRef.current = true;
      const reqId = requestIdRef.current;
      try {
        const res = await api.getReviewQueue({
          ...activeFilterParams,
          exclude_ids: currentExcludeIds,
          limit: QUEUE_BATCH_LIMIT,
        });
        if (reqId !== requestIdRef.current) return;
        setCards((prev) => {
          if (prev.length === 0) return res.items;
          const existingIds = new Set(prev.map((c) => c.transaction.id));
          const additions = res.items.filter((c) => !existingIds.has(c.transaction.id));
          return additions.length > 0 ? [...prev, ...additions] : prev;
        });
        setTotalUnverified(res.total_unverified);
        setSkippedInFilter(res.skipped_in_filter);
        setCanRecover(res.can_recover);
        setRecoverableCount(res.recoverable_count);
        onBadgeCountChange(res.badge_unverified);
      } catch {
        // Non-blocking background refill; next explicit action will retry cleanly.
      } finally {
        refillingRef.current = false;
      }
    },
    [activeFilterParams, onBadgeCountChange]
  );

  const activeCard = cards[0] ?? null;
  const nextCard = cards[1] ?? null;

  const applySameMerchant = activeCard
    ? bulkOverride?.txId === activeCard.transaction.id
      ? bulkOverride.value
      : activeCard.default_apply_same_merchant
    : true;

  const toggleApplySameMerchant = () => {
    if (!activeCard || submitting) return;
    setBulkOverride({
      txId: activeCard.transaction.id,
      value: !applySameMerchant,
    });
  };

  const commitSwipe = useCallback(
    async (direction: SwipeDirection) => {
      if (!activeCard || submitting) return;
      if (direction === 'left' && !activeCard.next_plausible_category) return;

      const cardId = activeCard.transaction.id;
      const shouldBulk =
        direction === 'right' || direction === 'left' ? applySameMerchant : false;

      setSubmitting(true);
      setFlyDir(direction);
      setDrag({ x: 0, y: 0, active: false });

      const animDelay = direction === 'down' ? 220 : 250;

      try {
        const [res] = await Promise.all([
          api.swipeTransaction(cardId, {
            direction,
            presented_alternative_id: activeCard.next_plausible_category?.id ?? null,
            apply_to_same_merchant: shouldBulk,
            max_confidence: maxConfidence,
            start_date: startDate || null,
            end_date: endDate || null,
            account_id: effectiveAccountId || null,
            hide_pending: hidePending,
            exclude_ids: skippedIdsRef.current,
          }),
          new Promise((resolve) => window.setTimeout(resolve, animDelay)),
        ]);

        setFlyDir(null);
        setCanRecover(res.can_recover);
        setRecoverableCount(res.recoverable_count);
        setTotalUnverified(res.remaining_unverified);
        onSwiped(res);

        if (direction === 'down' && res.updated_card) {
          const refreshed = res.updated_card;
          setCards((prev) => [
            refreshed,
            ...prev.filter((item) => item.transaction.id !== refreshed.transaction.id),
          ]);
          setReenterTick((t) => t + 1);
        } else {
          setSessionReviewed((count) => count + 1);
          setBulkOverride(null);

          const affectedSet = new Set(
            res.affected_tx_ids.length > 0 ? res.affected_tx_ids : [cardId]
          );

          // Remove any bulk-confirmed transactions from skippedIdsRef as well.
          const prevSkipped = skippedIdsRef.current;
          const nextSkipped = prevSkipped.filter((id) => !affectedSet.has(id));
          const skippedChanged = nextSkipped.length !== prevSkipped.length;
          if (skippedChanged) {
            skippedIdsRef.current = nextSkipped;
            setSkippedInFilter((cnt) =>
              Math.max(0, cnt - (prevSkipped.length - nextSkipped.length))
            );
          }

          const remainingLocal = cards.filter((item) => !affectedSet.has(item.transaction.id));
          setCards(remainingLocal);
          setReenterTick((t) => t + 1);

          if (remainingLocal.length === 0 && res.remaining_unverified > 0) {
            await loadQueue({ silent: true, overrideExcludeIds: nextSkipped });
          } else if (
            skippedChanged ||
            (remainingLocal.length < REFILL_LOW_WATERMARK &&
              res.remaining_unverified > remainingLocal.length)
          ) {
            void refillInBackground(nextSkipped);
          }
        }
      } catch (err) {
        setFlyDir(null);
        onToast(err instanceof Error ? err.message : 'Could not save swipe decision.');
      } finally {
        setSubmitting(false);
      }
    },
    [
      activeCard,
      submitting,
      applySameMerchant,
      maxConfidence,
      startDate,
      endDate,
      effectiveAccountId,
      hidePending,
      cards,
      onSwiped,
      onToast,
      loadQueue,
      refillInBackground,
    ]
  );

  const handleSkip = useCallback(async () => {
    if (!activeCard || submitting) return;
    const cardId = activeCard.transaction.id;

    setSubmitting(true);
    setFlyDir('skip');
    setDrag({ x: 0, y: 0, active: false });

    await new Promise((resolve) => window.setTimeout(resolve, 185));

    const nextSkipped = skippedIdsRef.current.includes(cardId)
      ? skippedIdsRef.current
      : [...skippedIdsRef.current, cardId];
    skippedIdsRef.current = nextSkipped;
    const remainingLocal = cards.filter((item) => item.transaction.id !== cardId);
    const nextTotal = Math.max(0, totalUnverified - 1);

    setFlyDir(null);
    setBulkOverride(null);
    setSkippedInFilter((cnt) => cnt + 1);
    setCards(remainingLocal);
    setTotalUnverified(nextTotal);
    setReenterTick((t) => t + 1);
    setSubmitting(false);

    if (remainingLocal.length === 0 && nextTotal > 0) {
      await loadQueue({ silent: true, overrideExcludeIds: nextSkipped });
    } else if (remainingLocal.length < REFILL_LOW_WATERMARK && nextTotal > remainingLocal.length) {
      void refillInBackground(nextSkipped);
    }
  }, [activeCard, submitting, cards, totalUnverified, loadQueue, refillInBackground]);

  const handleReviewSkipped = useCallback(async () => {
    if (submitting) return;
    skippedIdsRef.current = [];
    setSkippedInFilter(0);
    await loadQueue({ overrideExcludeIds: [] });
  }, [submitting, loadQueue]);

  const handleRecover = useCallback(async () => {
    if (!canRecover || submitting) return;
    setSubmitting(true);
    setDrag({ x: 0, y: 0, active: false });
    setFlyDir(null);

    try {
      const res = await api.recoverLastSwipe({
        max_confidence: maxConfidence,
        start_date: startDate || undefined,
        end_date: endDate || undefined,
        account_id: effectiveAccountId || undefined,
        hide_pending: hidePending,
        exclude_ids: skippedIdsRef.current,
      });

      setCanRecover(res.can_recover);
      setRecoverableCount(res.recoverable_count);
      if (res.previous_direction !== 'down') {
        setSessionReviewed((count) => Math.max(0, count - 1));
      }

      const recoveredId = res.recovered_card?.transaction.id;
      const nextSkipped = recoveredId
        ? skippedIdsRef.current.filter((id) => id !== recoveredId)
        : skippedIdsRef.current;
      if (nextSkipped.length !== skippedIdsRef.current.length) {
        skippedIdsRef.current = nextSkipped;
      }

      onRecovered(res);

      const fresh = await api.getReviewQueue({
        ...activeFilterParams,
        exclude_ids: nextSkipped,
        limit: QUEUE_BATCH_LIMIT,
      });
      setTotalUnverified(fresh.total_unverified);
      setSkippedInFilter(fresh.skipped_in_filter);
      setCanRecover(fresh.can_recover);
      setRecoverableCount(fresh.recoverable_count);
      onBadgeCountChange(fresh.badge_unverified);

      if (res.recovered_card && res.matches_active_filter) {
        const rest = fresh.items.filter(
          (item) => item.transaction.id !== res.recovered_card!.transaction.id
        );
        setCards([res.recovered_card, ...rest]);
      } else {
        setCards(fresh.items);
      }
      setBulkOverride(null);
      setReenterTick((t) => t + 1);
    } catch (err) {
      onToast(err instanceof Error ? err.message : 'Failed to recover last swipe.');
    } finally {
      setSubmitting(false);
    }
  }, [
    canRecover,
    submitting,
    maxConfidence,
    startDate,
    endDate,
    effectiveAccountId,
    hidePending,
    activeFilterParams,
    onRecovered,
    onBadgeCountChange,
    onToast,
  ]);

  // Keyboard shortcuts: ← switch, ↓ neither, → confirm, S skip, Z / Ctrl+Z recover.
  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if (submitting) return;
      if (
        document.activeElement &&
        ['INPUT', 'TEXTAREA', 'SELECT'].includes(document.activeElement.tagName)
      ) {
        return;
      }
      const keyLower = e.key.toLowerCase();
      if (keyLower === 'z' && !e.altKey && canRecover) {
        e.preventDefault();
        void handleRecover();
        return;
      }
      if (!activeCard) return;
      if (keyLower === 's' && !e.metaKey && !e.ctrlKey && !e.altKey) {
        e.preventDefault();
        void handleSkip();
        return;
      }
      if (keyLower === 'i' && !e.metaKey && !e.ctrlKey && !e.altKey) {
        e.preventDefault();
        void commitSwipe('income');
        return;
      }
      if (e.key === 'ArrowRight') {
        e.preventDefault();
        void commitSwipe('right');
      } else if (e.key === 'ArrowLeft' && activeCard.next_plausible_category) {
        e.preventDefault();
        void commitSwipe('left');
      } else if (e.key === 'ArrowDown') {
        e.preventDefault();
        void commitSwipe('down');
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [activeCard, submitting, canRecover, commitSwipe, handleRecover, handleSkip]);

  // Preference update helpers
  const selectDatePreset = (preset: Exclude<SwipeDatePreset, 'custom'>) => {
    setCustomDateOpen(false);
    onUpdatePreferences({
      ...preferences,
      swipe_date_preset: preset,
      swipe_start_date: null,
      swipe_end_date: null,
    });
  };

  const openCustomDate = () => {
    const shouldOpen = datePreset !== 'custom' || !customDateOpen;
    setCustomDateOpen(shouldOpen);
    if (datePreset !== 'custom') {
      // Seed custom start date from the currently resolved window if one is active.
      const resolved = resolveSwipeDateWindow(preferences);
      onUpdatePreferences({
        ...preferences,
        swipe_date_preset: 'custom',
        swipe_start_date: resolved.startDate || null,
        swipe_end_date: resolved.endDate || null,
      });
    }
  };

  const handleCustomStartChange = (val: string) => {
    const nextStart = val || null;
    const nextEnd =
      nextStart && preferences.swipe_end_date && preferences.swipe_end_date < nextStart
        ? null
        : preferences.swipe_end_date;
    onUpdatePreferences({
      ...preferences,
      swipe_date_preset: 'custom',
      swipe_start_date: nextStart,
      swipe_end_date: nextEnd,
    });
  };

  const handleCustomEndChange = (val: string) => {
    const nextEnd = val || null;
    const nextStart =
      nextEnd && preferences.swipe_start_date && preferences.swipe_start_date > nextEnd
        ? nextEnd
        : preferences.swipe_start_date;
    onUpdatePreferences({
      ...preferences,
      swipe_date_preset: 'custom',
      swipe_start_date: nextStart,
      swipe_end_date: nextEnd,
    });
  };

  const setMaxConfidencePref = (nextConf: number) => {
    if (nextConf === maxConfidence) return;
    onUpdatePreferences({ ...preferences, swipe_max_confidence: nextConf });
  };

  const setSortByPref = (nextSort: SwipeSortBy) => {
    if (nextSort === sortBy) return;
    onUpdatePreferences({ ...preferences, swipe_sort_by: nextSort });
  };

  const toggleHidePendingPref = () => {
    onUpdatePreferences({ ...preferences, swipe_hide_pending: !hidePending });
  };

  const resetAllFilters = () => {
    setAccountId('');
    setCustomDateOpen(false);
    skippedIdsRef.current = [];
    setSkippedInFilter(0);
    onUpdatePreferences({
      swipe_date_preset: 'all',
      swipe_start_date: null,
      swipe_end_date: null,
      swipe_max_confidence: 99,
      swipe_sort_by: 'confidence',
      swipe_hide_pending: false,
    });
  };

  const handlePointerDown = (e: React.PointerEvent<HTMLDivElement>) => {
    if (submitting || !activeCard) return;
    e.currentTarget.setPointerCapture(e.pointerId);
    startRef.current = { x: e.clientX, y: e.clientY, pointerId: e.pointerId };
    setDrag({ x: 0, y: 0, active: true });
  };

  const handlePointerMove = (e: React.PointerEvent<HTMLDivElement>) => {
    if (!startRef.current || startRef.current.pointerId !== e.pointerId) return;
    const dx = e.clientX - startRef.current.x;
    const dy = e.clientY - startRef.current.y;
    setDrag({ x: dx, y: Math.max(-28, dy * 0.78), active: true });
  };

  const handlePointerUp = (e: React.PointerEvent<HTMLDivElement>) => {
    if (!startRef.current || startRef.current.pointerId !== e.pointerId) return;
    const dx = e.clientX - startRef.current.x;
    const dy = e.clientY - startRef.current.y;
    startRef.current = null;

    const absX = Math.abs(dx);
    const absY = Math.abs(dy);

    if (dx > DRAG_THRESHOLD_X && absX >= absY) {
      void commitSwipe('right');
    } else if (
      dx < -DRAG_THRESHOLD_X &&
      absX >= absY &&
      activeCard?.next_plausible_category
    ) {
      void commitSwipe('left');
    } else if (dy > DRAG_THRESHOLD_Y && dy > absX) {
      void commitSwipe('down');
    } else {
      setDrag({ x: 0, y: 0, active: false });
    }
  };

  const linkedAccountCount = institutions.reduce((sum, i) => sum + i.accounts.length, 0);

  if (linkedAccountCount === 0) {
    return (
      <section>
        <div className="page-header">
          <div>
            <h1 className="page-title">Swipe to Categorize</h1>
            <p className="page-subtitle">
              Quickly confirm or correct categories on low-confidence expenses.
            </p>
          </div>
        </div>
        <div className="empty-state">
          <div className="empty-icon">
            <Building2 size={24} />
          </div>
          <h2 className="empty-title">No bank accounts linked yet</h2>
          <p className="empty-desc">
            Link a bank account first to start swiping through ambiguous Zelle, Venmo, check, and
            card transactions.
          </p>
          <button type="button" className="btn btn-primary" onClick={onOpenLinkModal}>
            <Plus size={16} />
            Link a Bank Account
          </button>
        </div>
      </section>
    );
  }

  // Smooth continuous drag intent + stamp opacity (0 -> 1 as user drags toward threshold).
  let intent: SwipeDirection | null =
    flyDir && flyDir !== 'skip' ? flyDir : null;
  let stampOpacity = intent ? 1 : 0;
  if (!intent && drag.active) {
    const absX = Math.abs(drag.x);
    const absY = Math.abs(drag.y);
    if (drag.y > 24 && drag.y > absX * 1.1) {
      intent = 'down';
      stampOpacity = Math.min(1, drag.y / DRAG_THRESHOLD_Y);
    } else if (drag.x > 12 && absX >= absY) {
      intent = 'right';
      stampOpacity = Math.min(1, drag.x / DRAG_THRESHOLD_X);
    } else if (drag.x < -12 && absX >= absY && activeCard?.next_plausible_category) {
      intent = 'left';
      stampOpacity = Math.min(1, absX / DRAG_THRESHOLD_X);
    }
  }

  const cardTransform = flyDir
    ? flyDir === 'right'
      ? 'translate3d(460px, 28px, 0) rotate(22deg)'
      : flyDir === 'left'
        ? 'translate3d(-460px, 28px, 0) rotate(-22deg)'
        : flyDir === 'income'
          ? 'translate3d(0, -150px, 0) scale(0.95)'
          : flyDir === 'skip'
            ? 'translate3d(0, -110px, 0) scale(0.95)'
            : 'translate3d(0, 190px, 0) scale(0.92)'
    : `translate3d(${drag.x}px, ${drag.y}px, 0) rotate(${drag.x * 0.052}deg)`;

  const isSnapBack = !drag.active && !flyDir;

  const hasDateFilter = Boolean(startDate || endDate);
  const dateRangeLabel = formatSwipeDateRangeLabel(startDate, endDate);
  const secondaryFilterCount =
    (maxConfidence < 99 ? 1 : 0) +
    (sortBy !== 'confidence' ? 1 : 0) +
    (effectiveAccountId ? 1 : 0) +
    (hidePending ? 1 : 0);
  const hasAnyNarrowFilter = hasDateFilter || secondaryFilterCount > 0;

  const progressTotal = sessionReviewed + totalUnverified;
  const progressPct =
    progressTotal > 0 ? Math.min(100, Math.round((sessionReviewed / progressTotal) * 100)) : 0;

  const showRawDesc =
    activeCard &&
    activeCard.transaction.raw_description.trim().length > 0 &&
    normalizeLabel(activeCard.transaction.raw_description) !==
      normalizeLabel(activeCard.transaction.merchant_name);

  return (
    <section>
      <div className="page-header swipe-page-header">
        <div>
          <h1 className="page-title">Swipe to Categorize</h1>
          <p className="page-subtitle">
            {totalUnverified > 0
              ? `${totalUnverified} ${totalUnverified === 1 ? 'expense' : 'expenses'} left • ${dateRangeLabel} • ${SORT_LABELS[sortBy]}`
              : `All caught up for ${dateRangeLabel.toLowerCase()}.`}
          </p>
        </div>

        <button
          id="swipe-filters-toggle"
          type="button"
          className={`swipe-filter-toggle-btn ${mobileFiltersOpen || secondaryFilterCount > 0 ? 'active' : ''}`}
          onClick={() => setMobileFiltersOpen((open) => !open)}
          aria-expanded={mobileFiltersOpen}
        >
          <SlidersHorizontal size={14} />
          <span>Options</span>
          {secondaryFilterCount > 0 && (
            <span className="swipe-filter-badge tabular">{secondaryFilterCount}</span>
          )}
        </button>
      </div>

      {/* Compact Persistent Date Range Bar */}
      <div className="date-range-bar swipe-date-bar">
        <div className="date-presets-row swipe-presets-scroll" role="group" aria-label="Swipe date range">
          <span className="date-presets-icon" aria-hidden="true">
            <Calendar size={14} />
          </span>
          {SWIPE_DATE_PRESETS.map((preset) => (
            <button
              key={preset.key}
              id={`swipe-date-${preset.key}`}
              type="button"
              className={`date-preset-chip ${datePreset === preset.key ? 'active' : ''}`}
              onClick={() => selectDatePreset(preset.key)}
            >
              {preset.label}
            </button>
          ))}
          <button
            id="swipe-date-custom"
            type="button"
            className={`date-preset-chip ${datePreset === 'custom' ? 'active' : ''}`}
            onClick={openCustomDate}
          >
            {datePreset === 'custom' && hasDateFilter ? dateRangeLabel : 'Custom'}
          </button>
        </div>

        {datePreset === 'custom' && customDateOpen && (
          <div className="date-custom-grid">
            <label className="date-field">
              <span className="date-field-label">Starting Date</span>
              <input
                id="swipe-start-date"
                type="date"
                className="input date-input"
                value={preferences.swipe_start_date ?? ''}
                max={preferences.swipe_end_date || undefined}
                onChange={(e) => handleCustomStartChange(e.target.value)}
              />
            </label>
            <label className="date-field">
              <span className="date-field-label">End Date (Optional)</span>
              <input
                id="swipe-end-date"
                type="date"
                className="input date-input"
                value={preferences.swipe_end_date ?? ''}
                min={preferences.swipe_start_date || undefined}
                onChange={(e) => handleCustomEndChange(e.target.value)}
              />
            </label>
            <div className="date-custom-footer">
              <span>
                {hasDateFilter ? dateRangeLabel : 'Pick a starting date to skip older history'}
              </span>
              <div className="date-active-actions">
                {hasDateFilter && (
                  <button
                    type="button"
                    className="date-link-btn"
                    onClick={() => selectDatePreset('all')}
                  >
                    Clear
                  </button>
                )}
                <button
                  type="button"
                  className="date-link-btn"
                  onClick={() => setCustomDateOpen(false)}
                >
                  Done
                </button>
              </div>
            </div>
          </div>
        )}
      </div>

      {/* Secondary Filters & Sort Bar (Always visible on desktop, collapsible on mobile) */}
      <div className={`swipe-controls-bar ${mobileFiltersOpen ? 'open' : ''}`}>
        <div className="segmented swipe-conf-segmented" role="tablist" aria-label="Confidence filter">
          <button
            id="review-filter-all"
            type="button"
            className={`segmented-btn ${maxConfidence === 99 ? 'active' : ''}`}
            onClick={() => setMaxConfidencePref(99)}
          >
            All (&lt;100%)
          </button>
          <button
            id="review-filter-low"
            type="button"
            className={`segmented-btn ${maxConfidence === 59 ? 'active' : ''}`}
            onClick={() => setMaxConfidencePref(59)}
          >
            Low (&lt;60%)
          </button>
        </div>

        <select
          id="swipe-sort-select"
          className="select swipe-control-select"
          aria-label="Sort review deck"
          value={sortBy}
          onChange={(e) => setSortByPref(e.target.value as SwipeSortBy)}
        >
          <option value="confidence">Sort: Lowest reliability</option>
          <option value="date_desc">Sort: Newest first</option>
          <option value="amount_desc">Sort: Largest amount</option>
        </select>

        {allAccounts.length > 1 && (
          <select
            id="swipe-account-select"
            className="select swipe-control-select"
            aria-label="Filter by account"
            value={effectiveAccountId}
            onChange={(e) => setAccountId(e.target.value)}
          >
            <option value="">All Accounts</option>
            {allAccounts.map((acc) => (
              <option key={acc.id} value={acc.id}>
                {acc.label}
              </option>
            ))}
          </select>
        )}

        <label className="swipe-pending-toggle">
          <input
            id="swipe-hide-pending"
            type="checkbox"
            checked={hidePending}
            onChange={toggleHidePendingPref}
          />
          <span>Hide pending</span>
        </label>
      </div>

      {/* Session Progress Strip */}
      {(sessionReviewed > 0 || skippedInFilter > 0) && (
        <div className="swipe-progress-strip">
          <div className="swipe-progress-meta">
            {sessionReviewed > 0 && (
              <span className="swipe-progress-count tabular">
                <Check size={13} />
                {sessionReviewed} reviewed this session
              </span>
            )}
            {skippedInFilter > 0 && (
              <button
                type="button"
                className="swipe-skipped-link"
                disabled={submitting}
                onClick={handleReviewSkipped}
              >
                {skippedInFilter} skipped · Revisit
              </button>
            )}
          </div>
          {sessionReviewed > 0 && progressTotal > 0 && (
            <div className="swipe-progress-track" aria-hidden="true">
              <div className="swipe-progress-fill" style={{ width: `${progressPct}%` }} />
            </div>
          )}
        </div>
      )}

      {loading ? (
        <div className="card" style={{ padding: 48, textAlign: 'center', color: 'var(--ink-muted)' }}>
          Loading review deck…
        </div>
      ) : !activeCard ? (
        <div className="empty-state">
          <div className="empty-icon">
            <CheckCircle2 size={26} />
          </div>
          <h2 className="empty-title">
            {skippedInFilter > 0 ? 'All non-skipped cards reviewed!' : 'All caught up!'}
          </h2>
          <p className="empty-desc">
            {skippedInFilter > 0
              ? `You skipped ${skippedInFilter} ${skippedInFilter === 1 ? 'expense' : 'expenses'} in this filter. Bring them back whenever you're ready.`
              : hasAnyNarrowFilter
                ? `No unverified expenses remain in this filter (${dateRangeLabel}${maxConfidence < 99 ? ', <60% confidence' : ''}).`
                : 'Every single expense has been verified at 100% category reliability.'}
          </p>
          <div style={{ display: 'flex', gap: 10, justifyContent: 'center', flexWrap: 'wrap' }}>
            {skippedInFilter > 0 && (
              <button
                id="swipe-btn-review-skipped"
                type="button"
                className="btn btn-primary"
                disabled={submitting}
                onClick={handleReviewSkipped}
              >
                <SkipForward size={15} />
                <span>
                  Review {skippedInFilter} Skipped {skippedInFilter === 1 ? 'Card' : 'Cards'}
                </span>
              </button>
            )}
            {canRecover && (
              <button
                id="swipe-btn-recover"
                type="button"
                className="swipe-recover-btn"
                disabled={submitting}
                onClick={handleRecover}
              >
                <RotateCcw size={15} />
                <span>Recover Last Swipe</span>
              </button>
            )}
            {maxConfidence < 99 && (
              <button
                type="button"
                className="btn btn-secondary"
                onClick={() => setMaxConfidencePref(99)}
              >
                Show All Unverified
              </button>
            )}
            {hasAnyNarrowFilter && (
              <button
                type="button"
                className="btn btn-secondary"
                onClick={resetAllFilters}
              >
                Reset Filters
              </button>
            )}
          </div>
        </div>
      ) : (
        <div className="swipe-stage">
          <div className="swipe-deck">
            {/* Incoming next card peeking from the top */}
            {nextCard && (
              <div
                className={`swipe-card swipe-card-peek ${flyDir ? 'promoting' : ''}`}
                aria-hidden="true"
              >
                <span className="swipe-peek-merchant">
                  Up next: {nextCard.transaction.merchant_name}
                </span>
                <span className="swipe-peek-amount tabular">
                  {formatCurrency(nextCard.transaction.amount)}
                </span>
              </div>
            )}

            {/* Active Draggable Card */}
            <div
              key={`${activeCard.transaction.id}:${reenterTick}`}
              id="active-swipe-card"
              className={`swipe-card swipe-card-active ${drag.active ? 'dragging' : ''} ${
                reenterTick > 0 && !flyDir && !drag.active ? 'swipe-card-reenter' : ''
              }`}
              style={{
                transform: cardTransform,
                opacity: flyDir ? 0 : 1,
                transition: drag.active
                  ? 'none'
                  : isSnapBack
                    ? 'transform 0.34s cubic-bezier(0.22, 1.28, 0.36, 1), opacity 0.2s ease'
                    : 'transform 0.26s cubic-bezier(0.22, 0.85, 0.32, 1), opacity 0.22s ease',
              }}
              onPointerDown={handlePointerDown}
              onPointerMove={handlePointerMove}
              onPointerUp={handlePointerUp}
              onPointerCancel={handlePointerUp}
            >
              {/* Drag Intent Stamp */}
              {intent === 'right' && (
                <div className="swipe-stamp stamp-right" style={{ opacity: stampOpacity }}>
                  ✓ Confirm: {activeCard.current_category.name}
                </div>
              )}
              {intent === 'left' && activeCard.next_plausible_category && (
                <div className="swipe-stamp stamp-left" style={{ opacity: stampOpacity }}>
                  ← Switch: {activeCard.next_plausible_category.name}
                </div>
              )}
              {intent === 'down' && (
                <div className="swipe-stamp stamp-down" style={{ opacity: stampOpacity }}>
                  ↓ Neither — Next Options
                </div>
              )}
              {intent === 'income' && (
                <div className="swipe-stamp stamp-income" style={{ opacity: stampOpacity }}>
                  +$ Mark as Income
                </div>
              )}

              {/* Card Top Meta: Reliability Score, Status Pills & Date */}
              <div className="swipe-card-top">
                <div
                  className={`confidence-pill conf-${confidenceTone(
                    activeCard.transaction.category_confidence
                  )}`}
                >
                  <span className="tabular">
                    {activeCard.transaction.category_confidence}% reliable
                  </span>
                  <span className="confidence-mini-track">
                    <span
                      className="confidence-mini-fill"
                      style={{ width: `${activeCard.transaction.category_confidence}%` }}
                    />
                  </span>
                </div>

                <div className="swipe-card-top-right">
                  {activeCard.transaction.is_pending && (
                    <span className="pill pill-pending">Pending</span>
                  )}
                  {activeCard.transaction.amount < 0 && (
                    <span className="pill swipe-refund-pill">Refund</span>
                  )}
                  <span className="card-meta tabular">
                    {formatSwipeCardDate(activeCard.transaction.date)}
                  </span>
                </div>
              </div>

              {/* Concise Transaction Info */}
              <div className="swipe-card-body">
                <div className="swipe-card-merchant">
                  {activeCard.transaction.merchant_name}
                </div>
                {showRawDesc && (
                  <div className="swipe-card-raw-desc" title={activeCard.transaction.raw_description}>
                    {activeCard.transaction.raw_description}
                  </div>
                )}
                <div
                  className={`swipe-card-amount tabular ${
                    activeCard.transaction.amount < 0 ? 'is-refund' : ''
                  }`}
                >
                  {formatCurrency(activeCard.transaction.amount)}
                </div>

                <div className="swipe-card-meta-row">
                  <span className="swipe-account-tag">
                    {activeCard.transaction.account_type === 'credit' ? (
                      <CreditCard size={13} />
                    ) : (
                      <Landmark size={13} />
                    )}
                    {activeCard.transaction.account_name} ••{activeCard.transaction.account_mask}
                  </span>
                  <span className="pill pill-channel">
                    {activeCard.transaction.payment_channel.toUpperCase()}
                  </span>
                </div>

                {/* Original Bank Category Code */}
                <div className="bank-code-box">
                  <div className="bank-code-label">Original Bank Category</div>
                  <div className="bank-code-value">
                    <code>{activeCard.transaction.bank_category_code || 'N/A'}</code>
                    {activeCard.transaction.bank_category_label && (
                      <span> · {activeCard.transaction.bank_category_label}</span>
                    )}
                  </div>
                </div>

                {activeCard.transaction.user_note.trim().length > 0 && (
                  <div className="swipe-note-box">
                    <StickyNote size={13} style={{ flexShrink: 0 }} />
                    <span>{activeCard.transaction.user_note}</span>
                  </div>
                )}

                {/* Interactive Same-Merchant / Remember Rule Toggle */}
                <button
                  id="same-merchant-toggle"
                  type="button"
                  className={`same-merchant-banner same-merchant-toggle ${
                    applySameMerchant ? 'is-on' : 'is-off'
                  }`}
                  onPointerDown={(e) => e.stopPropagation()}
                  onClick={(e) => {
                    e.stopPropagation();
                    toggleApplySameMerchant();
                  }}
                  aria-pressed={applySameMerchant}
                >
                  <span className="same-merchant-check" aria-hidden="true">
                    {applySameMerchant ? <Check size={12} /> : <Layers size={12} />}
                  </span>
                  <span className="same-merchant-text">
                    {applySameMerchant
                      ? activeCard.same_merchant_count > 1
                        ? `Apply to all ${activeCard.same_merchant_count} "${activeCard.same_merchant_label || activeCard.transaction.merchant_name}" & remember`
                        : `Remember "${activeCard.same_merchant_label || activeCard.transaction.merchant_name}" for future syncs`
                      : activeCard.same_merchant_count > 1
                        ? `Only this expense · Tap to apply to all ${activeCard.same_merchant_count}`
                        : `Only this expense · Won't save merchant rule`}
                  </span>
                </button>

                {activeCard.rejected_categories.length > 0 && (
                  <div className="swipe-rejected-row">
                    <span>Ruled out:</span>
                    {activeCard.rejected_categories.map((cat) => (
                      <span key={cat.id} className="swipe-rejected-chip">
                        <span className="cat-swatch" style={{ background: cat.color }} />
                        {cat.name}
                      </span>
                    ))}
                  </div>
                )}
              </div>

              {/* Left vs Right Choice Preview inside card */}
              <div className="swipe-choice-bar">
                <div className="swipe-choice swipe-choice-left">
                  <span className="swipe-choice-dir">← Swipe Left (Next)</span>
                  {activeCard.next_plausible_category ? (
                    <span className="swipe-choice-cat">
                      <span
                        className="cat-swatch"
                        style={{ background: activeCard.next_plausible_category.color }}
                      />
                      {activeCard.next_plausible_category.name}
                    </span>
                  ) : (
                    <span className="card-meta">No other option</span>
                  )}
                </div>

                <div className="swipe-choice swipe-choice-right">
                  <span className="swipe-choice-dir">Swipe Right (Current) →</span>
                  <span className="swipe-choice-cat">
                    <span
                      className="cat-swatch"
                      style={{ background: activeCard.current_category.color }}
                    />
                    {activeCard.current_category.name}
                  </span>
                </div>
              </div>
            </div>
          </div>

          {/* One-Tap Action Buttons (Desktop & Accessibility Fallback) */}
          <div className="swipe-actions">
            <button
              id="swipe-btn-left"
              type="button"
              className="swipe-action-btn swipe-action-left"
              disabled={submitting || !activeCard.next_plausible_category}
              onClick={() => void commitSwipe('left')}
            >
              <ArrowLeft size={18} />
              <span>
                {activeCard.next_plausible_category
                  ? activeCard.next_plausible_category.name
                  : 'None'}
              </span>
            </button>

            <button
              id="swipe-btn-down"
              type="button"
              className="swipe-action-btn swipe-action-down"
              disabled={submitting}
              onClick={() => void commitSwipe('down')}
            >
              <ArrowDown size={18} />
              <span>Neither</span>
            </button>

            <button
              id="swipe-btn-right"
              type="button"
              className="swipe-action-btn swipe-action-right"
              disabled={submitting}
              onClick={() => void commitSwipe('right')}
            >
              <span>{activeCard.current_category.name}</span>
              <ArrowRight size={18} />
            </button>
          </div>

          {/* Secondary Actions: Recover (Undo), Mark as Income & Skip for Now */}
          <div className="swipe-recover-row">
            <button
              id="swipe-btn-recover"
              type="button"
              className="swipe-recover-btn"
              disabled={submitting || !canRecover}
              onClick={() => void handleRecover()}
            >
              <RotateCcw size={15} />
              <span>
                Recover{recoverableCount > 1 ? ` (${recoverableCount})` : ''}
              </span>
            </button>

            <button
              id="swipe-btn-income"
              type="button"
              className={`swipe-recover-btn swipe-income-btn ${
                activeCard.transaction.amount < 0 ? 'is-suggested' : ''
              }`}
              disabled={submitting}
              onClick={() => void commitSwipe('income')}
            >
              <TrendingUp size={15} />
              <span>Mark as Income</span>
            </button>

            <button
              id="swipe-btn-skip"
              type="button"
              className="swipe-recover-btn swipe-skip-btn"
              disabled={submitting}
              onClick={() => void handleSkip()}
            >
              <span>Skip</span>
              <SkipForward size={15} />
            </button>
          </div>

          <p className="swipe-hint swipe-hint-desktop">
            Drag card or use keys: <strong>←</strong> next plausible • <strong>↓</strong> neither •{' '}
            <strong>→</strong> confirm • <strong>I</strong> income • <strong>S</strong> skip •{' '}
            <strong>Z</strong> recover
          </p>
          <p className="swipe-hint swipe-hint-mobile">
            Swipe card left, right, or down — or tap below
          </p>
        </div>
      )}
    </section>
  );
}
