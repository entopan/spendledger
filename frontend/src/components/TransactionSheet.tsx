import { useEffect, useState } from 'react';
import { X } from 'lucide-react';
import { api, formatCurrency, formatFullDateHeader } from '../api/client';
import type { Category, Transaction } from '../types/finance';

interface TransactionSheetProps {
  transaction: Transaction | null;
  categories: Category[];
  onClose: () => void;
  onSaved: (updated: Transaction) => void;
}

export function TransactionSheet({
  transaction,
  categories,
  onClose,
  onSaved,
}: TransactionSheetProps) {
  const [merchantName, setMerchantName] = useState('');
  const [categoryId, setCategoryId] = useState('');
  const [userNote, setUserNote] = useState('');
  const [isTransfer, setIsTransfer] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!transaction) return;
    setMerchantName(transaction.merchant_name);
    setCategoryId(transaction.category_id);
    setUserNote(transaction.user_note);
    setIsTransfer(transaction.is_transfer);
    setError(null);
  }, [transaction]);

  if (!transaction) return null;

  const handleSave = async (e: React.FormEvent) => {
    e.preventDefault();
    setSaving(true);
    setError(null);
    try {
      const updated = await api.updateTransaction(transaction.id, {
        merchant_name: merchantName.trim() || transaction.merchant_name,
        category_id: categoryId,
        user_note: userNote,
        is_transfer: isTransfer,
      });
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
        if (e.target === e.currentTarget && !saving) onClose();
      }}
    >
      <div className="modal-panel">
        <div className="modal-header">
          <div>
            <h2 id="tx-sheet-title" className="modal-title">
              Edit Expense
            </h2>
            <div className="card-meta">
              {formatFullDateHeader(transaction.date)} • {transaction.account_name} (••••{' '}
              {transaction.account_mask})
            </div>
          </div>
          <button
            type="button"
            className="icon-btn"
            aria-label="Close"
            onClick={onClose}
            disabled={saving}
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
            marginBottom: 16,
          }}
        >
          <div>
            <div style={{ fontSize: 12, color: 'var(--ink-muted)' }}>Amount</div>
            <div
              className="tabular"
              style={{ fontFamily: 'var(--font-display)', fontSize: 24, fontWeight: 700 }}
            >
              {formatCurrency(transaction.amount)}
            </div>
          </div>
          <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap', justifyContent: 'flex-end' }}>
            <span className="pill pill-channel">{transaction.payment_channel.toUpperCase()}</span>
            <span className="pill pill-category tabular">
              {transaction.category_confidence}% reliable
            </span>
            {transaction.is_pending && <span className="pill pill-pending">Pending</span>}
          </div>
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
                Mark as internal transfer / credit card payment (exclude from spending totals)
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
              <code>{transaction.bank_category_code || 'NONE'}</code>
              {transaction.bank_category_label && (
                <span> ({transaction.bank_category_label})</span>
              )}
            </div>
            <div>
              Raw statement text: <code>{transaction.raw_description}</code>
            </div>
          </div>

          <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 8 }}>
            <button
              type="button"
              className="btn btn-secondary"
              onClick={onClose}
              disabled={saving}
            >
              Cancel
            </button>
            <button
              id="save-tx-btn"
              type="submit"
              className="btn btn-primary"
              disabled={saving}
            >
              {saving ? 'Saving…' : 'Save Changes'}
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}
