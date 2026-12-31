import { useCallback, useEffect, useRef, useState } from 'react';
import {
  ArrowDown,
  ArrowLeft,
  ArrowRight,
  Building2,
  CheckCircle2,
  CreditCard,
  Landmark,
  Layers,
  Plus,
  RotateCcw,
} from 'lucide-react';
import { api, formatCurrency, formatShortDate } from '../api/client';
import type {
  Institution,
  RecoverSwipeResponse,
  ReviewCard,
  SwipeDirection,
  SwipeResponse,
} from '../types/finance';

interface ReviewPageProps {
  institutions: Institution[];
  refreshKey: number;
  onSwiped: (res: SwipeResponse) => void;
  onRecovered: (res: RecoverSwipeResponse) => void;
  onOpenLinkModal: () => void;
}

const DRAG_THRESHOLD_X = 85;
const DRAG_THRESHOLD_Y = 75;

function confidenceTone(score: number): 'low' | 'mid' | 'high' {
  if (score < 50) return 'low';
  if (score < 80) return 'mid';
  return 'high';
}

export function ReviewPage({
  institutions,
  refreshKey,
  onSwiped,
  onRecovered,
  onOpenLinkModal,
}: ReviewPageProps) {
  const [maxConfidence, setMaxConfidence] = useState<number>(99);
  const [cards, setCards] = useState<ReviewCard[]>([]);
  const [totalUnverified, setTotalUnverified] = useState(0);
  const [canRecover, setCanRecover] = useState(false);
  const [recoverableCount, setRecoverableCount] = useState(0);
  const [loading, setLoading] = useState(true);
  const [submitting, setSubmitting] = useState(false);

  // Drag / fly-out / re-enter animation state
  const [drag, setDrag] = useState({ x: 0, y: 0, active: false });
  const [flyDir, setFlyDir] = useState<SwipeDirection | null>(null);
  const [reenterTick, setReenterTick] = useState(0);
  const startRef = useRef<{ x: number; y: number; pointerId: number } | null>(null);

  const loadQueue = useCallback(async () => {
    setLoading(true);
    try {
      const res = await api.getReviewQueue(maxConfidence, 40);
      setCards(res.items);
      setTotalUnverified(res.total_unverified);
      setCanRecover(res.can_recover);
      setRecoverableCount(res.recoverable_count);
    } finally {
      setLoading(false);
    }
  }, [maxConfidence]);

  useEffect(() => {
    loadQueue();
  }, [loadQueue, refreshKey]);

  const activeCard = cards[0] ?? null;
  const nextCard = cards[1] ?? null;

  const commitSwipe = useCallback(
    async (direction: SwipeDirection) => {
      if (!activeCard || submitting) return;
      if (direction === 'left' && !activeCard.next_plausible_category) return;

      setSubmitting(true);
      setFlyDir(direction);
      setDrag({ x: 0, y: 0, active: false });

      // Wait briefly for the card fly-out animation while calling the API in parallel.
      const animDelay = direction === 'down' ? 230 : 265;

      try {
        const [res] = await Promise.all([
          api.swipeTransaction(
            activeCard.transaction.id,
            direction,
            activeCard.next_plausible_category?.id ?? null
          ),
          new Promise((resolve) => window.setTimeout(resolve, animDelay)),
        ]);

        setFlyDir(null);
        setCanRecover(res.can_recover);
        setRecoverableCount(res.recoverable_count);
        onSwiped(res);

        if (direction === 'down' && res.updated_card) {
          // Immediately bring the same card right back in from the top with fresh category options.
          const refreshed = res.updated_card;
          setCards((prev) => [
            refreshed,
            ...prev.filter((item) => item.transaction.id !== refreshed.transaction.id),
          ]);
          setTotalUnverified(res.remaining_unverified);
          setReenterTick((t) => t + 1);
        } else {
          // Refresh queue so same-merchant confirmed cards leave immediately, and drop new card in from top.
          const fresh = await api.getReviewQueue(maxConfidence, 40);
          setCards(fresh.items);
          setTotalUnverified(fresh.total_unverified);
          setCanRecover(fresh.can_recover);
          setRecoverableCount(fresh.recoverable_count);
          setReenterTick((t) => t + 1);
        }
      } catch {
        setFlyDir(null);
      } finally {
        setSubmitting(false);
      }
    },
    [activeCard, submitting, maxConfidence, onSwiped]
  );

  const handleRecover = useCallback(async () => {
    if (!canRecover || submitting) return;
    setSubmitting(true);
    setDrag({ x: 0, y: 0, active: false });
    setFlyDir(null);

    try {
      const res = await api.recoverLastSwipe();
      setCanRecover(res.can_recover);
      setRecoverableCount(res.recoverable_count);
      onRecovered(res);

      const fresh = await api.getReviewQueue(maxConfidence, 40);
      setTotalUnverified(fresh.total_unverified);
      setCanRecover(fresh.can_recover);
      setRecoverableCount(fresh.recoverable_count);

      if (res.recovered_card) {
        // Pin the recovered card right back to the top of the deck and animate it dropping in from top.
        const rest = fresh.items.filter(
          (item) => item.transaction.id !== res.recovered_card!.transaction.id
        );
        setCards([res.recovered_card, ...rest]);
      } else {
        setCards(fresh.items);
      }
      setReenterTick((t) => t + 1);
    } finally {
      setSubmitting(false);
    }
  }, [canRecover, submitting, maxConfidence, onRecovered]);

  // Keyboard shortcuts for fast desktop triage (ArrowRight / ArrowLeft / ArrowDown / Z or Ctrl+Z).
  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if (submitting) return;
      if (
        document.activeElement &&
        ['INPUT', 'TEXTAREA', 'SELECT'].includes(document.activeElement.tagName)
      ) {
        return;
      }
      if ((e.key.toLowerCase() === 'z' && (e.metaKey || e.ctrlKey || !e.altKey)) && canRecover) {
        e.preventDefault();
        handleRecover();
        return;
      }
      if (!activeCard) return;
      if (e.key === 'ArrowRight') {
        e.preventDefault();
        commitSwipe('right');
      } else if (e.key === 'ArrowLeft' && activeCard.next_plausible_category) {
        e.preventDefault();
        commitSwipe('left');
      } else if (e.key === 'ArrowDown') {
        e.preventDefault();
        commitSwipe('down');
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [activeCard, submitting, canRecover, commitSwipe, handleRecover]);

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

    if (dx > DRAG_THRESHOLD_X && Math.abs(dx) >= dy) {
      commitSwipe('right');
    } else if (
      dx < -DRAG_THRESHOLD_X &&
      Math.abs(dx) >= dy &&
      activeCard?.next_plausible_category
    ) {
      commitSwipe('left');
    } else if (dy > DRAG_THRESHOLD_Y && dy > Math.abs(dx)) {
      commitSwipe('down');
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
  let intent: SwipeDirection | null = flyDir;
  let stampOpacity = flyDir ? 1 : 0;
  if (!intent && drag.active) {
    if (drag.y > 24 && drag.y > Math.abs(drag.x) * 1.1) {
      intent = 'down';
      stampOpacity = Math.min(1, drag.y / DRAG_THRESHOLD_Y);
    } else if (drag.x > 12 && Math.abs(drag.x) >= drag.y) {
      intent = 'right';
      stampOpacity = Math.min(1, drag.x / DRAG_THRESHOLD_X);
    } else if (drag.x < -12 && Math.abs(drag.x) >= drag.y && activeCard?.next_plausible_category) {
      intent = 'left';
      stampOpacity = Math.min(1, Math.abs(drag.x) / DRAG_THRESHOLD_X);
    }
  }

  const cardTransform = flyDir
    ? flyDir === 'right'
      ? 'translate3d(460px, 28px, 0) rotate(22deg)'
      : flyDir === 'left'
        ? 'translate3d(-460px, 28px, 0) rotate(-22deg)'
        : 'translate3d(0, 190px, 0) scale(0.92)'
    : `translate3d(${drag.x}px, ${drag.y}px, 0) rotate(${drag.x * 0.052}deg)`;

  const isSnapBack = !drag.active && !flyDir;

  return (
    <section>
      <div className="page-header">
        <div>
          <h1 className="page-title">Swipe to Categorize</h1>
          <p className="page-subtitle">
            {totalUnverified > 0
              ? `${totalUnverified} expenses below ${maxConfidence + 1}% confidence • Lowest reliability first`
              : 'All expenses in this filter are 100% confirmed.'}
          </p>
        </div>

        <div className="segmented" role="tablist" aria-label="Confidence filter">
          <button
            id="review-filter-all"
            type="button"
            className={`segmented-btn ${maxConfidence === 99 ? 'active' : ''}`}
            onClick={() => setMaxConfidence(99)}
          >
            All Unverified (&lt;100%)
          </button>
          <button
            id="review-filter-low"
            type="button"
            className={`segmented-btn ${maxConfidence === 59 ? 'active' : ''}`}
            onClick={() => setMaxConfidence(59)}
          >
            Low Confidence (&lt;60%)
          </button>
        </div>
      </div>

      {loading ? (
        <div className="card" style={{ padding: 48, textAlign: 'center', color: 'var(--ink-muted)' }}>
          Loading review deck…
        </div>
      ) : !activeCard ? (
        <div className="empty-state">
          <div className="empty-icon">
            <CheckCircle2 size={26} />
          </div>
          <h2 className="empty-title">All caught up!</h2>
          <p className="empty-desc">
            {maxConfidence < 99
              ? 'No low-confidence expenses remain. Switch to "All Unverified" to review higher-confidence items.'
              : 'Every single expense has been verified at 100% category reliability.'}
          </p>
          <div style={{ display: 'flex', gap: 10, justifyContent: 'center', flexWrap: 'wrap' }}>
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
                onClick={() => setMaxConfidence(99)}
              >
                Show All Unverified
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
                    : 'transform 0.27s cubic-bezier(0.22, 0.85, 0.32, 1), opacity 0.23s ease',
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

              {/* Card Top Meta: Reliability Score & Date */}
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
                <span className="card-meta">
                  {formatShortDate(activeCard.transaction.date)}
                </span>
              </div>

              {/* Concise Transaction Info */}
              <div className="swipe-card-body">
                <div className="swipe-card-merchant">
                  {activeCard.transaction.merchant_name}
                </div>
                <div className="swipe-card-amount tabular">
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

                {activeCard.same_merchant_count > 1 && (
                  <div className="same-merchant-banner" id="same-merchant-banner">
                    <Layers size={14} style={{ flexShrink: 0 }} />
                    <span>
                      Swiping ← or → confirms all {activeCard.same_merchant_count} expenses from
                      this merchant
                    </span>
                  </div>
                )}

                {activeCard.transaction.rejected_category_ids.length > 0 && (
                  <div className="card-meta" style={{ marginTop: 8 }}>
                    Previously ruled out {activeCard.transaction.rejected_category_ids.length}{' '}
                    {activeCard.transaction.rejected_category_ids.length === 1
                      ? 'category'
                      : 'categories'}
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
              onClick={() => commitSwipe('left')}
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
              onClick={() => commitSwipe('down')}
            >
              <ArrowDown size={18} />
              <span>Neither</span>
            </button>

            <button
              id="swipe-btn-right"
              type="button"
              className="swipe-action-btn swipe-action-right"
              disabled={submitting}
              onClick={() => commitSwipe('right')}
            >
              <span>{activeCard.current_category.name}</span>
              <ArrowRight size={18} />
            </button>
          </div>

          {/* Recover (Undo Last Swipe) */}
          <div className="swipe-recover-row">
            <button
              id="swipe-btn-recover"
              type="button"
              className="swipe-recover-btn"
              disabled={submitting || !canRecover}
              onClick={handleRecover}
            >
              <RotateCcw size={15} />
              <span>
                Recover{recoverableCount > 1 ? ` (${recoverableCount})` : ' Last Swipe'}
              </span>
            </button>
          </div>

          <p className="swipe-hint swipe-hint-desktop">
            Drag card or use keys: <strong>←</strong> next plausible • <strong>↓</strong> neither •{' '}
            <strong>→</strong> confirm • <strong>Z</strong> recover
          </p>
          <p className="swipe-hint swipe-hint-mobile">
            Swipe card left, right, or down — or tap below
          </p>
        </div>
      )}
    </section>
  );
}
