import { useState } from 'react';
import { ChevronLeft, Plus, Trash2 } from 'lucide-react';
import { api, formatCurrency } from '../api/client';
import type { Category } from '../types/finance';

interface CategoriesPageProps {
  categories: Category[];
  onCategoriesChanged: (msg: string) => void;
  onSelectCategory: (categoryId: string) => void;
  onBack?: () => void;
}

const SWATCH_COLORS = [
  '#2D6A4F',
  '#C86D51',
  '#3B6E8C',
  '#B07D3B',
  '#5A6B8C',
  '#0F766E',
  '#9D4E6D',
  '#4D7C0F',
  '#64748B',
];

export function CategoriesPage({
  categories,
  onCategoriesChanged,
  onSelectCategory,
  onBack,
}: CategoriesPageProps) {
  const [newName, setNewName] = useState('');
  const [newColor, setNewColor] = useState(SWATCH_COLORS[0]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const handleCreate = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!newName.trim()) return;
    setBusy(true);
    setError(null);
    try {
      const created = await api.createCategory(newName.trim(), newColor);
      setNewName('');
      onCategoriesChanged(`Added category "${created.name}".`);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to create category.');
    } finally {
      setBusy(false);
    }
  };

  const handleDelete = async (cat: Category) => {
    setBusy(true);
    setError(null);
    try {
      await api.deleteCategory(cat.id);
      onCategoriesChanged(`Deleted "${cat.name}" (expenses moved to Other).`);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not delete category.');
    } finally {
      setBusy(false);
    }
  };

  return (
    <section>
      <div className="page-header">
        <div>
          {onBack && (
            <button
              id="categories-back-btn"
              type="button"
              className="btn-inline-back"
              onClick={onBack}
            >
              <ChevronLeft size={15} />
              <span>Accounts</span>
            </button>
          )}
          <h1 className="page-title">Categories</h1>
          <p className="page-subtitle">
            Organize expenses your way. Add new categories anytime as your needs evolve.
          </p>
        </div>
      </div>

      <div className="overview-two-col">
        {/* Category List */}
        <div className="card">
          <div className="card-header">
            <h2 className="card-title">Active Categories ({categories.length})</h2>
            <span className="card-meta">All-time totals</span>
          </div>

          <div className="cat-list">
            {categories.map((cat) => (
              <div
                key={cat.id}
                style={{
                  display: 'flex',
                  alignItems: 'center',
                  justifyContent: 'space-between',
                  gap: 10,
                  padding: '10px 12px',
                  borderRadius: 10,
                  border: '1px solid var(--border-hairline)',
                }}
              >
                <button
                  type="button"
                  style={{
                    display: 'flex',
                    alignItems: 'center',
                    gap: 10,
                    background: 'transparent',
                    border: 'none',
                    cursor: 'pointer',
                    textAlign: 'left',
                    padding: 0,
                    flex: 1,
                    minWidth: 0,
                  }}
                  onClick={() => onSelectCategory(cat.id)}
                >
                  <span
                    className="cat-swatch"
                    style={{ width: 14, height: 14, borderRadius: 4, background: cat.color }}
                  />
                  <div>
                    <div className="cat-name">{cat.name}</div>
                    <div className="cat-count">
                      {cat.transaction_count}{' '}
                      {cat.transaction_count === 1 ? 'expense' : 'expenses'}
                    </div>
                  </div>
                </button>

                <div style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
                  <span className="cat-amount tabular">{formatCurrency(cat.total_spend)}</span>
                  {cat.id !== 'cat_other' && (
                    <button
                      type="button"
                      className="icon-btn"
                      aria-label={`Delete ${cat.name}`}
                      disabled={busy}
                      onClick={() => handleDelete(cat)}
                    >
                      <Trash2 size={14} />
                    </button>
                  )}
                </div>
              </div>
            ))}
          </div>
        </div>

        {/* Add Category Card */}
        <div className="card">
          <div className="card-header">
            <h2 className="card-title">Add Custom Category</h2>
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

          <form onSubmit={handleCreate}>
            <div className="form-field">
              <label htmlFor="new-category-name" className="form-label">
                Category Name
              </label>
              <input
                id="new-category-name"
                className="input"
                placeholder="e.g., Fitness, Utilities, Coffee"
                value={newName}
                onChange={(e) => setNewName(e.target.value)}
                required
              />
            </div>

            <div className="form-field">
              <span className="form-label">Color</span>
              <div className="color-swatches">
                {SWATCH_COLORS.map((hex) => (
                  <button
                    key={hex}
                    type="button"
                    aria-label={`Select color ${hex}`}
                    className={`swatch-btn ${newColor === hex ? 'selected' : ''}`}
                    style={{ background: hex }}
                    onClick={() => setNewColor(hex)}
                  />
                ))}
              </div>
            </div>

            <button
              id="create-category-btn"
              type="submit"
              className="btn btn-primary"
              disabled={busy || !newName.trim()}
            >
              <Plus size={16} />
              Add Category
            </button>
          </form>
        </div>
      </div>
    </section>
  );
}
