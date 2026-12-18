import { useEffect, useState } from 'react';
import { ArrowLeftRight, CheckCircle2, ChevronDown, ChevronUp, Link2, Unlink, X } from 'lucide-react';
import { api, formatCurrency, formatFullDateHeader, formatShortDate } from '../api/client';
import type { Category, Transaction, TransferCandidate, TransferMatchType } from '../types/finance';

interface TransactionSheetProps {
  transaction: Transaction | null;
  categories: Category[];
  onClose: () => void;
  onSaved: (updated: Transaction) => void;
}

function getMatchTypeLabel(matchType?: TransferMatchType): string {
  switch (matchType) {
    case 'same_card_offset':
      return 'Same-Card Offset';
    case 'same_account_offset':
      return 'Account Reversal Offset';
    case 'cross_account':
      return 'Cross-Account Transfer';
    case 'manual':
      return 'Manual Pair';
    default:
      return 'Paired Transfer';
  }
}

export function TransactionSheet({
  transaction,
  categories,
  onClose,
  onSaved,
}: TransactionSheetProps) {
  const [activeTx, setActiveTx] = useState<Transaction | null>(transaction);
  const [merchantName, setMerchantName] = useState('');
  const [categoryId, setCategoryId] = useState('');
  const [userNote, setUserNote] = useState('');
  const [isTransfer, setIsTransfer] = useState(false);
  const [saving, setSaving] = useState(false);
  const [pairBusy, setPairBusy] = useState(false);
  const [pickerOpen, setPickerOpen] = useState(false);
  const [loadingCandidates, setLoadingCandidates] = useState(false);
  const [candidates, setCandidates] = useState<TransferCandidate[]>([]);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    setActiveTx(transaction);
    if (!transaction) return;
    setMerchantName(transaction.merchant_name);
    setCategoryId(transaction.category_id);
    setUserNote(transaction.user_note);
    setIsTransfer(transaction.is_transfer);
    setPickerOpen(false);
    setCandidates([]);
    setError(null);
  }, [transaction]);

  if (!activeTx) return null;

  const busy = saving || pairBusy;

  const handleTogglePicker = async () => {
    if (pickerOpen) {
      setPickerOpen(false);
      return;
    }
    setPickerOpen(true);
    setLoadingCandidates(true);
    setError(null);
    try {
      const list = await api.getPairCandidates(activeTx.id, 15);
      setCandidates(list);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to load matching transactions.');
    } finally {
      setLoadingCandidates(false);
    }
  };

  const handlePair = async (partnerId: string) => {
    setPairBusy(true);
    setError(null);
    try {
      const updated = await api.pairTransaction(activeTx.id, partnerId);
      setActiveTx(updated);
      setIsTransfer(updated.is_transfer);
      setPickerOpen(false);
      onSaved(updated);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to pair transactions.');
    } finally {
      setPairBusy(false);
    }
  };

  const handleUnpair = async () => {
    setPairBusy(true);
    setError(null);
    try {
      const updated = await api.unpairTransaction(activeTx.id);
      setActiveTx(updated);
      setIsTransfer(updated.is_transfer);
      onSaved(updated);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to unpair transactions.');
    } finally {
      setPairBusy(false);
    }
  };

  const handleSave = async (e: React.FormEvent) => {
    e.preventDefault();
    setSaving(true);
    setError(null);
    try {
      const payload: {
        merchant_name: string;
        category_id: string;
        user_note: string;
        is_transfer?: boolean;
      } = {
        merchant_name: merchantName.trim() || activeTx.merchant_name,
        category_id: categoryId,
        user_note: userNote,
      };
      if (isTransfer !== activeTx.is_transfer) {
        payload.is_transfer = isTransfer;
      }
      const updated = await api.updateTransaction(activeTx.id, payload);
      onSaved(updated);
      onClose();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to save transaction.');
    } finally {
      setSaving(false);
    }
  };

  return (
    <div
      className="overlay"
      role="dialog"
      aria-modal="true"
      aria-labelledby="tx-sheet-title"
      onClick={(e) => {
        if (e.target === e.currentTarget && !busy) onClose();
      }}
    >
      <div className="modal-panel">
        <div className="modal-header">
          <div>
            <h2 id="tx-sheet-title" className="modal-title">
              Edit Expense
            </h2>
            <div className="card-meta">
              {formatFullDateHeader(activeTx.date)} • {activeTx.account_name} (••••{' '}
              {activeTx.account_mask})
            </div>
          </div>
          <button
            type="button"
            className="icon-btn"
            aria-label="Close"
            onClick={onClose}
            disabled={busy}
          >
            <X size={17} />
          </button>
        </div>

        <div
          style={{
            display: 'flex',
            alignItems: 'baseline',
            justifyContent: 'space-between',
            padding: '12px 14px',
            borderRadius: 12,
            background: 'var(--bg-subtle)',
            marginBottom: 14,
          }}
        >
          <div>
            <div style={{ fontSize: 12, color: 'var(--ink-muted)' }}>Amount</div>
            <div
              className={`tabular ${
                activeTx.is_transfer ? 'tx-amount transfer' : activeTx.amount < 0 ? 'credit-offset' : ''
              }`}
              style={{ fontFamily: 'var(--font-display)', fontSize: 24, fontWeight: 700 }}
            >
              {formatCurrency(activeTx.amount)}
            </div>
          </div>
          <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap', justifyContent: 'flex-end' }}>
            <span className="pill pill-channel">{activeTx.payment_channel.toUpperCase()}</span>
            <span className="pill pill-category tabular">
              {activeTx.category_confidence}% reliable
            </span>
            {activeTx.is_pending && <span className="pill pill-pending">Pending</span>}
          </div>
        </div>

        {/* Paired Transfer / Offset Card */}
        <div className="pair-section">
          {activeTx.transfer_partner ? (
            <div className="pair-card" id="tx-paired-card">
              <div className="pair-card-header">
                <div className="pair-card-badge">
                  <Link2 size={13} />
                  <span>{getMatchTypeLabel(activeTx.transfer_match_type)}</span>
                </div>
                <button
                  id="unpair-tx-btn"
                  type="button"
                  className="btn btn-secondary btn-sm pair-unpair-btn"
                  onClick={handleUnpair}
                  disabled={busy}
                >
                  <Unlink size={13} />
                  <span>{pairBusy ? 'Unpairing…' : 'Unpair Both'}</span>
                </button>
              </div>
              <div className="pair-partner-box">
                <div className="pair-partner-main">
                  <div className="pair-partner-label">Paired With</div>
                  <div className="pair-partner-merchant">
                    {activeTx.transfer_partner.merchant_name}
                  </div>
                  <div className="pair-partner-meta">
                    {formatShortDate(activeTx.transfer_partner.date)} •{' '}
                    {activeTx.transfer_partner.account_name} ••
                    {activeTx.transfer_partner.account_mask}
                  </div>
                </div>
                <div
                  className={`pair-partner-amount tabular ${
                    activeTx.transfer_partner.amount < 0 ? 'credit-offset' : ''
                  }`}
                >
                  {formatCurrency(activeTx.transfer_partner.amount)}
                </div>
              </div>
              <div className="pair-footnote">
                Both transactions cancel out and are excluded from spending totals.
              </div>
            </div>
          ) : (
            <div className="pair-picker-shell">
              <button
                id="open-pair-picker-btn"
                type="button"
                className="pair-picker-trigger"
                onClick={handleTogglePicker}
                disabled={busy}
                aria-expanded={pickerOpen}
              >
                <span className="pair-picker-trigger-left">
                  <ArrowLeftRight size={14} />
                  <span>Pair with matching credit / transfer</span>
                </span>
                {pickerOpen ? <ChevronUp size={15} /> : <ChevronDown size={15} />}
              </button>

              {pickerOpen && (
                <div className="pair-candidates-list" id="pair-candidates-list">
                  {loadingCandidates ? (
                    <div className="pair-candidates-empty">Looking for opposite transactions…</div>
                  ) : candidates.length === 0 ? (
                    <div className="pair-candidates-empty">
                      No opposite-sign transactions found within 45 days.
                    </div>
                  ) : (
                    candidates.map((cand) => (
                      <div key={cand.id} className="pair-candidate-row">
                        <div className="pair-candidate-info">
                          <div className="pair-candidate-top">
                            <span className="pair-candidate-merchant">{cand.merchant_name}</span>
                            {cand.exact_amount_match && (
                              <span className="pill pill-exact-match">
                                <CheckCircle2 size={11} />
                                Exact match
                              </span>
                            )}
                          </div>
                          <div className="pair-candidate-meta">
                            {formatShortDate(cand.date)} (
                            {cand.days_apart === 0 ? 'same day' : `${cand.days_apart}d apart`}) •{' '}
                            {cand.account_name} ••{cand.account_mask}
                          </div>
                        </div>
                        <div className="pair-candidate-actions">
                          <span
                            className={`pair-candidate-amount tabular ${
                              cand.amount < 0 ? 'credit-offset' : ''
                            }`}
                          >
                            {formatCurrency(cand.amount)}
                          </span>
                          <button
                            id={`pair-candidate-btn-${cand.id}`}
                            type="button"
                            className="btn btn-primary btn-sm"
                            onClick={() => handlePair(cand.id)}
                            disabled={busy}
                          >
                            Pair
                          </button>
                        </div>
                      </div>
                    ))
                  )}
                </div>
              )}
            </div>
          )}
        </div>

        {error && (
          <div
            style={{
              padding: '9px 12px',
              borderRadius: 10,
              background: 'var(--danger-bg)',
              color: 'var(--danger)',
              fontSize: 13,
              marginBottom: 12,
            }}
          >
            {error}
          </div>
        )}

        <form onSubmit={handleSave}>
          <div className="form-field">
            <label htmlFor="tx-merchant-input" className="form-label">
              Merchant / Payee
            </label>
            <input
              id="tx-merchant-input"
              className="input"
              value={merchantName}
              onChange={(e) => setMerchantName(e.target.value)}
              required
            />
          </div>

          <div className="form-field">
            <label htmlFor="tx-category-select" className="form-label">
              Category (saving sets reliability to 100%)
            </label>
            <select
              id="tx-category-select"
              className="select"
              value={categoryId}
              onChange={(e) => setCategoryId(e.target.value)}
            >
              {categories.map((cat) => (
                <option key={cat.id} value={cat.id}>
                  {cat.name}
                </option>
              ))}
            </select>
          </div>

          <div className="form-field">
            <label htmlFor="tx-note-input" className="form-label">
              Personal Note (helpful for Zelle, Venmo, or checks)
            </label>
            <input
              id="tx-note-input"
              className="input"
              placeholder="e.g., Split dinner with friends, March yard work…"
              value={userNote}
              onChange={(e) => setUserNote(e.target.value)}
            />
          </div>

          <div className="form-field">
            <label className="toggle-label">
              <input
                id="tx-transfer-checkbox"
                type="checkbox"
                checked={isTransfer}
                onChange={(e) => setIsTransfer(e.target.checked)}
              />
              <span>
                {activeTx.transfer_partner
                  ? 'Excluded as paired transfer (unchecking unpairs both transactions)'
                  : 'Exclude from spending totals (manual internal transfer / credit card payment)'}
              </span>
            </label>
          </div>

          <div
            style={{
              fontSize: 11.5,
              color: 'var(--ink-muted)',
              padding: '10px 12px',
              borderRadius: 10,
              background: 'var(--bg-hover)',
              border: '1px solid var(--border-hairline)',
              marginBottom: 16,
              display: 'flex',
              flexDirection: 'column',
              gap: 4,
              wordBreak: 'break-word',
            }}
          >
            <div>
              Bank category code:{' '}
              <code>{activeTx.bank_category_code || 'NONE'}</code>
              {activeTx.bank_category_label && (
                <span> ({activeTx.bank_category_label})</span>
              )}
            </div>
            <div>
              Raw statement text: <code>{activeTx.raw_description}</code>
            </div>
          </div>

          <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 8 }}>
            <button
              type="button"
              className="btn btn-secondary"
              onClick={onClose}
              disabled={busy}
            >
              Cancel
            </button>
            <button
              id="save-tx-btn"
              type="submit"
              className="btn btn-primary"
              disabled={busy}
            >
              {saving ? 'Saving…' : 'Save Changes'}
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}
