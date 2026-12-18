import { useCallback, useEffect, useMemo, useState } from 'react';
import {
  AlertTriangle,
  Check,
  ChevronDown,
  Clock,
  CreditCard,
  Gift,
  Link2,
  Pencil,
  Plus,
  RotateCcw,
  Sparkles,
  Trash2,
  X,
} from 'lucide-react';
import { api, formatCurrency, formatShortDate, formatSignedCurrency } from '../api/client';
import type {
  Account,
  CardPerk,
  CardPerkProfile,
  CardPerkTemplate,
  Institution,
  PerkCadence,
  PerksDashboardResponse,
  PerkTrackingMode,
} from '../types/finance';

interface PerksPageProps {
  institutions: Institution[];
  refreshKey: number;
  onDataLoaded?: (dash: PerksDashboardResponse) => void;
  onNotify: (msg: string) => void;
}

type StatusFilter = 'all' | 'available' | 'used' | 'expiring';

const CADENCE_OPTIONS: { value: PerkCadence; label: string }[] = [
  { value: 'monthly', label: 'Monthly' },
  { value: 'quarterly', label: 'Quarterly' },
  { value: 'semiannual', label: 'Semi-Annual (Jan–Jun / Jul–Dec)' },
  { value: 'annual_calendar', label: 'Annual (Calendar Year)' },
  { value: 'annual_anniversary', label: 'Annual (Card Anniversary)' },
  { value: 'multi_year', label: 'Every 4 Years (e.g. Global Entry)' },
];

const MONTHS = [
  'January',
  'February',
  'March',
  'April',
  'May',
  'June',
  'July',
  'August',
  'September',
  'October',
  'November',
  'December',
];

function guessMatchingAccount(template: CardPerkTemplate, creditAccounts: Account[]): string {
  const tplName = `${template.card_name} ${template.issuer}`.toLowerCase();
  for (const acc of creditAccounts) {
    const accLabel = `${acc.name} ${acc.institution_name}`.toLowerCase();
    if (tplName.includes('platinum') && accLabel.includes('platinum')) return acc.id;
    if (tplName.includes('sapphire preferred') && accLabel.includes('sapphire')) return acc.id;
    if (tplName.includes('bilt') && accLabel.includes('bilt')) return acc.id;
  }
  return '';
}

export function PerksPage({
  institutions,
  refreshKey,
  onDataLoaded,
  onNotify,
}: PerksPageProps) {
  const [dashboard, setDashboard] = useState<PerksDashboardResponse | null>(null);
  const [templates, setTemplates] = useState<CardPerkTemplate[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [busyPerkId, setBusyPerkId] = useState<string | null>(null);

  const [selectedCardId, setSelectedCardId] = useState<string>('all');
  const [statusFilter, setStatusFilter] = useState<StatusFilter>('all');
  const [expandedHiddenCards, setExpandedHiddenCards] = useState<Record<string, boolean>>({});

  // Add Card modal
  const [addCardOpen, setAddCardOpen] = useState(false);
  const [selectedTemplateId, setSelectedTemplateId] = useState<string>('amex_platinum');
  const [newCardName, setNewCardName] = useState('');
  const [newCardFee, setNewCardFee] = useState('');
  const [newCardAccountId, setNewCardAccountId] = useState('');
  const [newCardRenewalMonth, setNewCardRenewalMonth] = useState(1);
  const [newCardRenewalDay, setNewCardRenewalDay] = useState(1);
  const [addCardSaving, setAddCardSaving] = useState(false);
  const [addCardError, setAddCardError] = useState<string | null>(null);

  // Edit Card modal
  const [editingCard, setEditingCard] = useState<CardPerkProfile | null>(null);
  const [editCardName, setEditCardName] = useState('');
  const [editCardFee, setEditCardFee] = useState('');
  const [editCardAccountId, setEditCardAccountId] = useState('');
  const [editCardRenewalMonth, setEditCardRenewalMonth] = useState(1);
  const [editCardRenewalDay, setEditCardRenewalDay] = useState(1);
  const [editCardSaving, setEditCardSaving] = useState(false);
  const [editCardError, setEditCardError] = useState<string | null>(null);

  // Add Perk modal
  const [addingPerkForCard, setAddingPerkForCard] = useState<CardPerkProfile | null>(null);
  const [newPerkName, setNewPerkName] = useState('');
  const [newPerkDesc, setNewPerkDesc] = useState('');
  const [newPerkAmount, setNewPerkAmount] = useState('');
  const [newPerkCadence, setNewPerkCadence] = useState<PerkCadence>('monthly');
  const [newPerkMode, setNewPerkMode] = useState<PerkTrackingMode>('hybrid');
  const [newPerkKeywords, setNewPerkKeywords] = useState('');
  const [newPerkSaving, setNewPerkSaving] = useState(false);
  const [newPerkError, setNewPerkError] = useState<string | null>(null);

  // Edit / Log Usage Perk sheet
  const [activePerk, setActivePerk] = useState<CardPerk | null>(null);
  const [usageAmountInput, setUsageAmountInput] = useState('');
  const [usageNoteInput, setUsageNoteInput] = useState('');
  const [editPerkModeOpen, setEditPerkModeOpen] = useState(false);
  const [editPerkName, setEditPerkName] = useState('');
  const [editPerkDesc, setEditPerkDesc] = useState('');
  const [editPerkAmount, setEditPerkAmount] = useState('');
  const [editPerkCadence, setEditPerkCadence] = useState<PerkCadence>('monthly');
  const [editPerkTracking, setEditPerkTracking] = useState<PerkTrackingMode>('hybrid');
  const [editPerkKeywords, setEditPerkKeywords] = useState('');
  const [editPerkActive, setEditPerkActive] = useState(true);
  const [perkSheetSaving, setPerkSheetSaving] = useState(false);
  const [perkSheetError, setPerkSheetError] = useState<string | null>(null);

  const creditAccounts = useMemo(
    () =>
      institutions.flatMap((inst) =>
        inst.accounts.filter((acc) => acc.type === 'credit')
      ),
    [institutions]
  );

  const applyDashboard = useCallback(
    (next: PerksDashboardResponse) => {
      setDashboard(next);
      onDataLoaded?.(next);
    },
    [onDataLoaded]
  );

  const loadData = useCallback(async () => {
    setError(null);
    try {
      const [dash, tpls] = await Promise.all([api.getPerks(), api.getPerkTemplates()]);
      applyDashboard(dash);
      setTemplates(tpls);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to load credit card perks.');
    } finally {
      setLoading(false);
    }
  }, [applyDashboard]);

  useEffect(() => {
    void loadData();
  }, [loadData, refreshKey]);

  const openAddCardModal = (presetId?: string) => {
    const targetId = presetId || templates[0]?.template_id || 'amex_platinum';
    const tpl = templates.find((t) => t.template_id === targetId) ?? templates[0];
    setSelectedTemplateId(targetId);
    if (tpl) {
      setNewCardName(tpl.template_id === 'custom' ? '' : tpl.card_name);
      setNewCardFee(String(tpl.annual_fee));
      setNewCardAccountId(guessMatchingAccount(tpl, creditAccounts));
    } else {
      setNewCardName('');
      setNewCardFee('0');
      setNewCardAccountId('');
    }
    setNewCardRenewalMonth(1);
    setNewCardRenewalDay(1);
    setAddCardError(null);
    setAddCardOpen(true);
  };

  const handleSelectTemplate = (tplId: string) => {
    setSelectedTemplateId(tplId);
    const tpl = templates.find((t) => t.template_id === tplId);
    if (!tpl) return;
    setNewCardName(tpl.template_id === 'custom' ? '' : tpl.card_name);
    setNewCardFee(String(tpl.annual_fee));
    setNewCardAccountId(guessMatchingAccount(tpl, creditAccounts));
  };

  const handleCreateCard = async (e: React.FormEvent) => {
    e.preventDefault();
    setAddCardSaving(true);
    setAddCardError(null);
    try {
      const fee = Math.max(0, Number.parseFloat(newCardFee || '0') || 0);
      const next = await api.createPerkCard({
        template_id: selectedTemplateId,
        card_name: newCardName.trim() || undefined,
        account_id: newCardAccountId || null,
        annual_fee: fee,
        renewal_month: newCardRenewalMonth,
        renewal_day: newCardRenewalDay,
      });
      applyDashboard(next);
      setAddCardOpen(false);
      onNotify(`Added ${newCardName.trim() || 'credit card'} perks tracker.`);
    } catch (err) {
      setAddCardError(err instanceof Error ? err.message : 'Could not add card.');
    } finally {
      setAddCardSaving(false);
    }
  };

  const openEditCardModal = (card: CardPerkProfile) => {
    setEditingCard(card);
    setEditCardName(card.card_name);
    setEditCardFee(String(card.annual_fee));
    setEditCardAccountId(card.account_id || '');
    setEditCardRenewalMonth(card.renewal_month);
    setEditCardRenewalDay(card.renewal_day);
    setEditCardError(null);
  };

  const handleSaveCard = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!editingCard) return;
    setEditCardSaving(true);
    setEditCardError(null);
    try {
      const fee = Math.max(0, Number.parseFloat(editCardFee || '0') || 0);
      const next = await api.updatePerkCard(editingCard.id, {
        card_name: editCardName.trim() || editingCard.card_name,
        annual_fee: fee,
        account_id: editCardAccountId || null,
        clear_account: !editCardAccountId,
        renewal_month: editCardRenewalMonth,
        renewal_day: editCardRenewalDay,
      });
      applyDashboard(next);
      setEditingCard(null);
      onNotify(`Updated ${editCardName.trim() || editingCard.card_name}.`);
    } catch (err) {
      setEditCardError(err instanceof Error ? err.message : 'Failed to update card.');
    } finally {
      setEditCardSaving(false);
    }
  };

  const handleDeleteCard = async (card: CardPerkProfile) => {
    const confirmed = window.confirm(
      `Remove "${card.card_name}" and all its tracked perks? Your linked bank account and transactions will not be affected.`
    );
    if (!confirmed) return;
    setEditCardSaving(true);
    try {
      const next = await api.deletePerkCard(card.id);
      applyDashboard(next);
      if (selectedCardId === card.id) setSelectedCardId('all');
      setEditingCard(null);
      onNotify(`Removed ${card.card_name} from Perks.`);
    } catch (err) {
      setEditCardError(err instanceof Error ? err.message : 'Failed to remove card.');
    } finally {
      setEditCardSaving(false);
    }
  };

  const openAddPerkModal = (card: CardPerkProfile) => {
    setAddingPerkForCard(card);
    setNewPerkName('');
    setNewPerkDesc('');
    setNewPerkAmount('');
    setNewPerkCadence('monthly');
    setNewPerkMode(card.account_id ? 'hybrid' : 'manual');
    setNewPerkKeywords('');
    setNewPerkError(null);
  };

  const handleCreatePerk = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!addingPerkForCard) return;
    const amt = Number.parseFloat(newPerkAmount);
    if (!newPerkName.trim() || Number.isNaN(amt) || amt <= 0) {
      setNewPerkError('Please enter a perk name and positive dollar amount.');
      return;
    }
    setNewPerkSaving(true);
    setNewPerkError(null);
    try {
      const kws = newPerkKeywords
        .split(',')
        .map((s) => s.trim())
        .filter(Boolean);
      const next = await api.createCardPerk(addingPerkForCard.id, {
        name: newPerkName.trim(),
        description: newPerkDesc.trim(),
        amount: amt,
        cadence: newPerkCadence,
        tracking_mode: newPerkMode,
        match_keywords: kws,
        match_sign: 'credit',
      });
      applyDashboard(next);
      setAddingPerkForCard(null);
      onNotify(`Added "${newPerkName.trim()}" to ${addingPerkForCard.card_name}.`);
    } catch (err) {
      setNewPerkError(err instanceof Error ? err.message : 'Could not create perk.');
    } finally {
      setNewPerkSaving(false);
    }
  };

  const openPerkDetail = (perk: CardPerk) => {
    setActivePerk(perk);
    setUsageAmountInput(perk.used_amount > 0 ? String(perk.used_amount) : String(perk.allowance));
    setUsageNoteInput(perk.manual_note || '');
    setEditPerkModeOpen(false);
    setEditPerkName(perk.name);
    setEditPerkDesc(perk.description);
    setEditPerkAmount(String(perk.amount));
    setEditPerkCadence(perk.cadence);
    setEditPerkTracking(perk.tracking_mode);
    setEditPerkKeywords(perk.match_keywords.join(', '));
    setEditPerkActive(perk.is_active);
    setPerkSheetError(null);
  };

  const handleQuickToggleUsed = async (perk: CardPerk) => {
    if (busyPerkId) return;
    setBusyPerkId(perk.id);
    try {
      if (perk.usage_source === 'manual' && perk.status === 'used') {
        const next = await api.setPerkUsage(perk.id, {
          period_key: perk.period_key,
          clear_override: true,
        });
        applyDashboard(next);
        onNotify(`Reset "${perk.name}" for ${perk.period_label}.`);
      } else {
        const next = await api.setPerkUsage(perk.id, {
          period_key: perk.period_key,
          is_marked_used: true,
        });
        applyDashboard(next);
        onNotify(
          `Marked "${perk.name}" used (${formatCurrency(perk.allowance)}) for ${perk.period_label}.`
        );
      }
    } catch (err) {
      onNotify(err instanceof Error ? err.message : 'Failed to update perk.');
    } finally {
      setBusyPerkId(null);
    }
  };

  const handleSaveManualUsage = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!activePerk) return;
    const amt = Number.parseFloat(usageAmountInput);
    if (Number.isNaN(amt) || amt < 0) {
      setPerkSheetError('Enter a valid amount (0 or greater).');
      return;
    }
    setPerkSheetSaving(true);
    setPerkSheetError(null);
    try {
      const next = await api.setPerkUsage(activePerk.id, {
        period_key: activePerk.period_key,
        manual_amount: amt,
        note: usageNoteInput.trim(),
      });
      applyDashboard(next);
      setActivePerk(null);
      onNotify(`Logged ${formatCurrency(Math.min(amt, activePerk.allowance))} for "${activePerk.name}".`);
    } catch (err) {
      setPerkSheetError(err instanceof Error ? err.message : 'Failed to log usage.');
    } finally {
      setPerkSheetSaving(false);
    }
  };

  const handleResetUsageToAuto = async () => {
    if (!activePerk) return;
    setPerkSheetSaving(true);
    setPerkSheetError(null);
    try {
      const next = await api.setPerkUsage(activePerk.id, {
        period_key: activePerk.period_key,
        clear_override: true,
      });
      applyDashboard(next);
      setActivePerk(null);
      onNotify(`Cleared manual override for "${activePerk.name}".`);
    } catch (err) {
      setPerkSheetError(err instanceof Error ? err.message : 'Failed to reset usage.');
    } finally {
      setPerkSheetSaving(false);
    }
  };

  const handleSavePerkSettings = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!activePerk) return;
    const amt = Number.parseFloat(editPerkAmount);
    if (!editPerkName.trim() || Number.isNaN(amt) || amt <= 0) {
      setPerkSheetError('Enter a valid perk name and amount.');
      return;
    }
    setPerkSheetSaving(true);
    setPerkSheetError(null);
    try {
      const kws = editPerkKeywords
        .split(',')
        .map((s) => s.trim())
        .filter(Boolean);
      const next = await api.updateCardPerk(activePerk.id, {
        name: editPerkName.trim(),
        description: editPerkDesc.trim(),
        amount: amt,
        cadence: editPerkCadence,
        tracking_mode: editPerkTracking,
        match_keywords: kws,
        is_active: editPerkActive,
      });
      applyDashboard(next);
      setActivePerk(null);
      onNotify(`Saved settings for "${editPerkName.trim()}".`);
    } catch (err) {
      setPerkSheetError(err instanceof Error ? err.message : 'Failed to save perk settings.');
    } finally {
      setPerkSheetSaving(false);
    }
  };

  const handleDeletePerk = async () => {
    if (!activePerk) return;
    const confirmed = window.confirm(`Delete perk "${activePerk.name}"?`);
    if (!confirmed) return;
    setPerkSheetSaving(true);
    try {
      const next = await api.deleteCardPerk(activePerk.id);
      applyDashboard(next);
      setActivePerk(null);
      onNotify(`Deleted "${activePerk.name}".`);
    } catch (err) {
      setPerkSheetError(err instanceof Error ? err.message : 'Failed to delete perk.');
    } finally {
      setPerkSheetSaving(false);
    }
  };

  const selectedTemplate = useMemo(
    () => templates.find((t) => t.template_id === selectedTemplateId) ?? null,
    [templates, selectedTemplateId]
  );

  const visibleCards = useMemo(() => {
    if (!dashboard) return [];
    if (selectedCardId === 'all') return dashboard.cards;
    return dashboard.cards.filter((c) => c.id === selectedCardId);
  }, [dashboard, selectedCardId]);

  const filterPerk = (p: CardPerk): boolean => {
    if (statusFilter === 'available') return p.status !== 'used';
    if (statusFilter === 'used') return p.status === 'used';
    if (statusFilter === 'expiring') return p.is_expiring_soon;
    return true;
  };

  return (
    <section>
      <div className="page-header">
        <div>
          <h1 className="page-title">Card Perks</h1>
          <p className="page-subtitle">
            Track statement credits, expiring benefits, and annual fee ROI across your cards.
          </p>
        </div>

        <button
          id="add-perk-card-btn"
          type="button"
          className="btn btn-primary"
          onClick={() => openAddCardModal()}
        >
          <Plus size={16} />
          Add Card
        </button>
      </div>

      {loading ? (
        <div className="card" style={{ padding: 36, textAlign: 'center', color: 'var(--ink-muted)' }}>
          Loading credit card perks…
        </div>
      ) : error ? (
        <div className="card" style={{ padding: 28, textAlign: 'center' }}>
          <p style={{ color: 'var(--danger)', marginBottom: 12 }}>{error}</p>
          <button type="button" className="btn btn-secondary btn-sm" onClick={() => void loadData()}>
            Retry
          </button>
        </div>
      ) : !dashboard || dashboard.cards.length === 0 ? (
        <div className="empty-state perks-empty-state">
          <div className="empty-icon">
            <Gift size={24} />
          </div>
          <h2 className="empty-title">Track every credit card perk</h2>
          <p className="empty-desc">
            Pick your cards below to auto-match statement credits (like CLEAR+, Hotel, Resy, and
            Digital Entertainment), check off monthly perks like Uber Cash, and see if your benefits
            cover your annual fees.
          </p>
          <div className="perks-quick-templates">
            {templates
              .filter((t) =>
                ['amex_platinum', 'chase_sapphire_preferred', 'bilt_obsidian', 'custom'].includes(
                  t.template_id
                )
              )
              .map((tpl) => (
                <button
                  key={tpl.template_id}
                  id={`quick-add-tpl-${tpl.template_id}`}
                  type="button"
                  className="perk-quick-tpl-btn"
                  onClick={() => openAddCardModal(tpl.template_id)}
                >
                  <span
                    className="perk-quick-tpl-dot"
                    style={{ background: tpl.card_color }}
                    aria-hidden="true"
                  />
                  <span className="perk-quick-tpl-info">
                    <strong>{tpl.card_name}</strong>
                    <span>
                      {tpl.template_id === 'custom'
                        ? 'Build your own perks'
                        : `${formatCurrency(tpl.annual_fee)}/yr • ${tpl.perks.length} perks`}
                    </span>
                  </span>
                  <Plus size={15} />
                </button>
              ))}
          </div>
        </div>
      ) : (
        <div className="perks-stack">
          {/* Portfolio ROI Hero Card */}
          <div className="card hero-card" id="perks-roi-hero">
            <div className="hero-top">
              <div>
                <div className="hero-label income-hero-label">
                  <span className="income-label-icon" aria-hidden="true">
                    <Sparkles size={13} />
                  </span>
                  <span>YTD Perks Redeemed</span>
                </div>
                <div
                  className={`hero-amount tabular ${
                    dashboard.total_ytd_redeemed > 0 ? 'income-val-pos' : ''
                  }`}
                >
                  {formatCurrency(dashboard.total_ytd_redeemed)}
                </div>
                {dashboard.total_annual_fees > 0 && (
                  <div
                    className={`delta-badge ${
                      dashboard.total_net_value >= 0 ? 'delta-down' : 'delta-flat'
                    }`}
                  >
                    <span className="tabular">
                      {dashboard.total_net_value >= 0
                        ? `${formatSignedCurrency(dashboard.total_net_value)} net value above fees (${dashboard.overall_fee_offset_percent}%)`
                        : `${formatCurrency(Math.abs(dashboard.total_net_value))} left to offset fees (${dashboard.overall_fee_offset_percent}%)`}
                    </span>
                  </div>
                )}
              </div>
              <span className="pill pill-category tabular">
                {dashboard.cards.length} {dashboard.cards.length === 1 ? 'card' : 'cards'}
              </span>
            </div>

            {dashboard.total_annual_fees > 0 && (
              <div className="perk-roi-bar-wrap" aria-label="Annual fee coverage">
                <div className="perk-roi-bar-track">
                  <div
                    className="perk-roi-bar-fill"
                    style={{
                      width: `${Math.min(100, Math.max(2, dashboard.overall_fee_offset_percent ?? 0))}%`,
                    }}
                  />
                </div>
              </div>
            )}

            <div className="split-row">
              <div className="split-stat">
                <span className="split-stat-label">Annual Fees</span>
                <span className="split-stat-val tabular">
                  {formatCurrency(dashboard.total_annual_fees)}
                </span>
              </div>
              <div className="split-stat">
                <span className="split-stat-label">Available Now</span>
                <span className="split-stat-val tabular">
                  {formatCurrency(dashboard.total_available_now)}
                </span>
              </div>
              <div className="split-stat">
                <span className="split-stat-label">
                  {dashboard.expiring_soon_count > 0
                    ? `Expiring (${dashboard.expiring_soon_count})`
                    : 'Expiring Soon'}
                </span>
                <span
                  className={`split-stat-val tabular ${
                    dashboard.expiring_soon_count > 0 ? 'perk-val-warn' : ''
                  }`}
                >
                  {dashboard.expiring_soon_count > 0
                    ? formatCurrency(dashboard.expiring_soon_value)
                    : 'None'}
                </span>
              </div>
            </div>
          </div>

          {/* Expiring Soon Alert Strip */}
          {dashboard.expiring_perks.length > 0 && (
            <div className="card perks-expiring-card" id="perks-expiring-card">
              <div className="perks-expiring-header">
                <div className="perks-expiring-title-wrap">
                  <AlertTriangle size={15} className="perk-val-warn" />
                  <h2 className="card-title" style={{ margin: 0 }}>
                    Expiring Soon
                  </h2>
                </div>
                <span className="card-meta tabular">
                  {formatCurrency(dashboard.expiring_soon_value)} unused
                </span>
              </div>
              <div className="perks-expiring-list">
                {dashboard.expiring_perks.slice(0, 5).map((perk) => (
                  <div key={`exp-${perk.id}`} className="perks-expiring-row">
                    <button
                      type="button"
                      className="perks-expiring-info"
                      onClick={() => openPerkDetail(perk)}
                    >
                      <span className="perks-expiring-name">{perk.name}</span>
                      <span className="perks-expiring-meta tabular">
                        {perk.card_name} • {formatCurrency(perk.remaining_amount)} left •{' '}
                        <strong className="perk-val-warn" style={{ whiteSpace: 'nowrap' }}>
                          {perk.days_remaining === 0
                            ? 'Ends today'
                            : `${perk.days_remaining}d left`}
                        </strong>
                      </span>
                    </button>
                    <button
                      id={`exp-mark-${perk.id}`}
                      type="button"
                      className="btn btn-secondary btn-sm perk-mini-btn"
                      disabled={busyPerkId === perk.id}
                      onClick={() => void handleQuickToggleUsed(perk)}
                    >
                      <Check size={12} />
                      <span>Used</span>
                    </button>
                  </div>
                ))}
              </div>
            </div>
          )}

          {/* Filter Strip */}
          <div className="perks-filter-strip">
            {dashboard.cards.length > 1 && (
              <div className="date-range-pills" role="group" aria-label="Filter by card">
                <button
                  type="button"
                  className={`date-pill ${selectedCardId === 'all' ? 'active' : ''}`}
                  onClick={() => setSelectedCardId('all')}
                >
                  All Cards
                </button>
                {dashboard.cards.map((card) => (
                  <button
                    key={card.id}
                    type="button"
                    className={`date-pill ${selectedCardId === card.id ? 'active' : ''}`}
                    onClick={() => setSelectedCardId(card.id)}
                  >
                    {card.card_name}
                  </button>
                ))}
              </div>
            )}

            <div className="segmented" role="tablist" aria-label="Filter perk status">
              {(
                [
                  ['all', 'All'],
                  ['available', 'Available'],
                  ['expiring', 'Expiring'],
                  ['used', 'Used'],
                ] as [StatusFilter, string][]
              ).map(([key, label]) => (
                <button
                  key={key}
                  id={`perks-status-${key}`}
                  type="button"
                  role="tab"
                  aria-selected={statusFilter === key}
                  className={`segmented-btn ${statusFilter === key ? 'active' : ''}`}
                  onClick={() => setStatusFilter(key)}
                >
                  {label}
                </button>
              ))}
            </div>
          </div>

          {/* Per-Card Perk Sections */}
          {visibleCards.map((card) => {
            const activePerks = card.perks.filter((p) => p.is_active);
            const inactivePerks = card.perks.filter((p) => !p.is_active);
            const filteredPerks = activePerks.filter(filterPerk);
            const showHidden = Boolean(expandedHiddenCards[card.id]);

            return (
              <div key={card.id} id={`perk-card-${card.id}`} className="card perk-card-section">
                {/* Metallic Wallet Card Header */}
                <div
                  className="perk-card-banner"
                  style={{
                    background: `linear-gradient(135deg, ${card.card_color} 0%, #141416 100%)`,
                  }}
                >
                  <div className="perk-card-banner-top">
                    <div style={{ minWidth: 0 }}>
                      <div className="perk-card-name-row">
                        <CreditCard size={15} />
                        <h2 className="perk-card-name">{card.card_name}</h2>
                      </div>
                      <div className="perk-card-sub">
                        {card.account_name
                          ? `${card.account_name} ••${card.account_mask}`
                          : 'Not linked to a synced card (manual tracking)'}
                      </div>
                    </div>

                    <div className="perk-card-banner-actions">
                      <button
                        id={`edit-perk-card-${card.id}`}
                        type="button"
                        className="perk-banner-btn"
                        title="Edit card settings"
                        onClick={() => openEditCardModal(card)}
                      >
                        <Pencil size={13} />
                        <span>Edit</span>
                      </button>
                      <button
                        id={`add-perk-for-${card.id}`}
                        type="button"
                        className="perk-banner-btn"
                        title="Add custom perk"
                        onClick={() => openAddPerkModal(card)}
                      >
                        <Plus size={13} />
                        <span>Perk</span>
                      </button>
                    </div>
                  </div>

                  <div className="perk-card-roi-grid tabular">
                    <div>
                      <div className="perk-card-roi-lbl">Annual Fee</div>
                      <div className="perk-card-roi-val">{formatCurrency(card.annual_fee)}</div>
                    </div>
                    <div>
                      <div className="perk-card-roi-lbl">Redeemed YTD</div>
                      <div className="perk-card-roi-val perk-roi-pos">
                        {formatCurrency(card.ytd_redeemed)}
                      </div>
                    </div>
                    <div>
                      <div className="perk-card-roi-lbl">Net ROI</div>
                      <div
                        className={`perk-card-roi-val ${
                          card.net_value >= 0 ? 'perk-roi-pos' : ''
                        }`}
                      >
                        {formatSignedCurrency(card.net_value)}
                      </div>
                    </div>
                  </div>

                  {card.annual_fee > 0 && (
                    <div className="perk-card-fee-bar">
                      <div
                        className="perk-card-fee-fill"
                        style={{
                          width: `${Math.min(100, Math.max(2, card.fee_offset_percent ?? 0))}%`,
                        }}
                      />
                    </div>
                  )}
                </div>

                {/* Perks List */}
                {filteredPerks.length === 0 ? (
                  <div className="perk-empty-list">
                    {activePerks.length === 0
                      ? 'No active perks on this card yet. Tap + Perk to add one.'
                      : 'No perks match the current status filter.'}
                  </div>
                ) : (
                  <div className="perk-rows-list">
                    {filteredPerks.map((perk) => {
                      const isBusy = busyPerkId === perk.id;
                      const firstMatch = perk.matched_transactions[0] ?? null;

                      return (
                        <div
                          key={perk.id}
                          id={`perk-row-${perk.id}`}
                          role="button"
                          tabIndex={0}
                          className={`perk-row ${perk.status === 'used' ? 'is-used' : ''}`}
                          onClick={() => openPerkDetail(perk)}
                          onKeyDown={(e) => {
                            if (e.target !== e.currentTarget) return;
                            if (e.key === 'Enter' || e.key === ' ') {
                              e.preventDefault();
                              openPerkDetail(perk);
                            }
                          }}
                        >
                          <div className="perk-row-main">
                            <div className="perk-row-top">
                              <div className="perk-row-title-group">
                                <span className="perk-row-name">{perk.name}</span>
                                <span className="pill pill-category">{perk.cadence_label}</span>
                                {perk.is_expiring_soon && (
                                  <span className="pill pill-pending tabular">
                                    <Clock size={10} style={{ marginRight: 3 }} />
                                    {perk.days_remaining === 0
                                      ? 'Today'
                                      : `${perk.days_remaining}d left`}
                                  </span>
                                )}
                              </div>

                              <div className="perk-row-amounts tabular">
                                <strong>{formatCurrency(perk.used_amount)}</strong>
                                <span className="perk-row-of">
                                  {' '}
                                  / {formatCurrency(perk.allowance)}
                                </span>
                              </div>
                            </div>

                            <div className="progress-track" style={{ marginTop: 6 }}>
                              <div
                                className="progress-fill"
                                style={{
                                  width: `${Math.max(perk.usage_percent, perk.used_amount > 0 ? 4 : 0)}%`,
                                  background:
                                    perk.status === 'used'
                                      ? 'var(--checking-color)'
                                      : perk.is_expiring_soon
                                        ? 'var(--warn-ink)'
                                        : 'var(--credit-color)',
                                }}
                              />
                            </div>

                            <div className="perk-row-meta">
                              <span className="tabular">{perk.period_label}</span>
                              {perk.usage_source === 'auto' && firstMatch && (
                                <span className="perk-match-chip">
                                  {firstMatch.is_paired_offset && <Link2 size={10} />}
                                  <span>
                                    Auto: {firstMatch.merchant_name} ({formatShortDate(firstMatch.date)})
                                    {perk.matched_transactions.length > 1
                                      ? ` +${perk.matched_transactions.length - 1}`
                                      : ''}
                                  </span>
                                </span>
                              )}
                              {perk.usage_source === 'manual' && (
                                <span className="perk-manual-chip">
                                  Manual{perk.manual_note ? ` · ${perk.manual_note}` : ''}
                                </span>
                              )}
                              {perk.usage_source === 'none' && perk.tracking_mode === 'manual' && (
                                <span className="perk-hint-chip">In-app benefit</span>
                              )}
                            </div>
                          </div>

                          <div className="perk-row-action">
                            {perk.status === 'used' && perk.usage_source === 'auto' ? (
                              <span className="pill pill-verified">Used ✓</span>
                            ) : perk.status === 'used' && perk.usage_source === 'manual' ? (
                              <button
                                id={`perk-quick-toggle-${perk.id}`}
                                type="button"
                                className="btn btn-secondary btn-sm perk-toggle-btn"
                                disabled={isBusy}
                                onClick={(e) => {
                                  e.stopPropagation();
                                  void handleQuickToggleUsed(perk);
                                }}
                              >
                                <RotateCcw size={12} />
                                <span>Undo</span>
                              </button>
                            ) : (
                              <button
                                id={`perk-quick-toggle-${perk.id}`}
                                type="button"
                                className="pill pill-confirm-btn pill-confirm-mid"
                                disabled={isBusy}
                                onClick={(e) => {
                                  e.stopPropagation();
                                  void handleQuickToggleUsed(perk);
                                }}
                              >
                                <Check size={11} strokeWidth={2.6} />
                                <span>{isBusy ? 'Saving…' : 'Mark Used'}</span>
                              </button>
                            )}
                          </div>
                        </div>
                      );
                    })}
                  </div>
                )}

                {inactivePerks.length > 0 && (
                  <div className="card-disclosure" style={{ marginTop: 6 }}>
                    <button
                      type="button"
                      className="card-disclosure-btn"
                      aria-expanded={showHidden}
                      onClick={() =>
                        setExpandedHiddenCards((prev) => ({ ...prev, [card.id]: !prev[card.id] }))
                      }
                    >
                      <span className="card-disclosure-left">
                        <span className="card-disclosure-meta">
                          Hidden perks ({inactivePerks.length})
                        </span>
                      </span>
                      <ChevronDown
                        size={15}
                        className={`disclosure-chevron ${showHidden ? 'open' : ''}`}
                      />
                    </button>
                    {showHidden && (
                      <div className="perk-rows-list" style={{ marginTop: 6 }}>
                        {inactivePerks.map((perk) => (
                          <button
                            key={perk.id}
                            type="button"
                            className="perk-hidden-row"
                            onClick={() => openPerkDetail(perk)}
                          >
                            <span>{perk.name}</span>
                            <span className="card-meta tabular">
                              {formatCurrency(perk.amount)} • {perk.cadence_label}
                            </span>
                          </button>
                        ))}
                      </div>
                    )}
                  </div>
                )}
              </div>
            );
          })}
        </div>
      )}

      {/* Add Card Modal */}
      {addCardOpen && (
        <div
          id="add-perk-card-modal"
          className="overlay"
          role="dialog"
          aria-modal="true"
          aria-labelledby="add-perk-card-title"
          onClick={(e) => {
            if (e.target === e.currentTarget && !addCardSaving) setAddCardOpen(false);
          }}
        >
          <div className="modal-panel">
            <div className="modal-header">
              <div>
                <h2 id="add-perk-card-title" className="modal-title">
                  Add Credit Card
                </h2>
                <div className="card-meta">Choose a preset template or start custom</div>
              </div>
              <button
                type="button"
                className="icon-btn"
                aria-label="Close"
                onClick={() => setAddCardOpen(false)}
                disabled={addCardSaving}
              >
                <X size={17} />
              </button>
            </div>

            <form onSubmit={handleCreateCard}>
              <div className="form-field">
                <label className="form-label">Card Template</label>
                <div className="perk-tpl-grid">
                  {templates.map((tpl) => (
                    <button
                      key={tpl.template_id}
                      id={`tpl-option-${tpl.template_id}`}
                      type="button"
                      className={`perk-tpl-card ${
                        selectedTemplateId === tpl.template_id ? 'selected' : ''
                      }`}
                      onClick={() => handleSelectTemplate(tpl.template_id)}
                    >
                      <div className="perk-tpl-card-top">
                        <span
                          className="split-dot"
                          style={{ background: tpl.card_color }}
                          aria-hidden="true"
                        />
                        <strong>{tpl.card_name}</strong>
                      </div>
                      <div className="perk-tpl-card-meta tabular">
                        {tpl.template_id === 'custom'
                          ? 'Custom perks'
                          : `${formatCurrency(tpl.annual_fee)}/yr • ${tpl.perks.length} perks`}
                      </div>
                    </button>
                  ))}
                </div>
              </div>

              <div className="form-field">
                <label htmlFor="perk-card-name-input" className="form-label">
                  Card Name
                </label>
                <input
                  id="perk-card-name-input"
                  className="input"
                  placeholder="e.g., Amex Platinum"
                  value={newCardName}
                  onChange={(e) => setNewCardName(e.target.value)}
                  required
                />
              </div>

              <div className="perk-form-two-col">
                <div className="form-field">
                  <label htmlFor="perk-card-fee-input" className="form-label">
                    Annual Fee ($)
                  </label>
                  <input
                    id="perk-card-fee-input"
                    type="number"
                    min="0"
                    step="0.01"
                    className="input"
                    value={newCardFee}
                    onChange={(e) => setNewCardFee(e.target.value)}
                  />
                </div>
                <div className="form-field">
                  <label htmlFor="perk-card-renewal-month" className="form-label">
                    Renewal Month
                  </label>
                  <select
                    id="perk-card-renewal-month"
                    className="select"
                    value={newCardRenewalMonth}
                    onChange={(e) => setNewCardRenewalMonth(Number(e.target.value))}
                  >
                    {MONTHS.map((m, idx) => (
                      <option key={m} value={idx + 1}>
                        {m}
                      </option>
                    ))}
                  </select>
                </div>
              </div>

              <div className="form-field">
                <label htmlFor="perk-card-account-select" className="form-label">
                  Link to Synced Credit Card (for auto-matching credits)
                </label>
                <select
                  id="perk-card-account-select"
                  className="select"
                  value={newCardAccountId}
                  onChange={(e) => setNewCardAccountId(e.target.value)}
                >
                  <option value="">None (manual tracking only)</option>
                  {creditAccounts.map((acc) => (
                    <option key={acc.id} value={acc.id}>
                      {acc.institution_name} — {acc.name} ••{acc.mask}
                    </option>
                  ))}
                </select>
              </div>

              {selectedTemplate && selectedTemplate.perks.length > 0 && (
                <div className="perk-tpl-preview">
                  <div className="perk-tpl-preview-head">
                    <span>Included Perks ({selectedTemplate.perks.length})</span>
                    <span className="tabular">
                      Up to {formatCurrency(selectedTemplate.total_annual_perk_value)}/yr
                    </span>
                  </div>
                  <div className="perk-tpl-preview-chips">
                    {selectedTemplate.perks.map((p) => (
                      <span key={p.name} className="pill pill-category">
                        {p.name} ({formatCurrency(p.amount)})
                      </span>
                    ))}
                  </div>
                </div>
              )}

              {addCardError && <div className="perk-error-box">{addCardError}</div>}

              <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 8 }}>
                <button
                  type="button"
                  className="btn btn-secondary"
                  onClick={() => setAddCardOpen(false)}
                  disabled={addCardSaving}
                >
                  Cancel
                </button>
                <button
                  id="submit-add-perk-card-btn"
                  type="submit"
                  className="btn btn-primary"
                  disabled={addCardSaving}
                >
                  {addCardSaving ? 'Adding…' : 'Add Card & Perks'}
                </button>
              </div>
            </form>
          </div>
        </div>
      )}

      {/* Edit Card Modal */}
      {editingCard && (
        <div
          id="edit-perk-card-modal"
          className="overlay"
          role="dialog"
          aria-modal="true"
          aria-labelledby="edit-perk-card-title"
          onClick={(e) => {
            if (e.target === e.currentTarget && !editCardSaving) setEditingCard(null);
          }}
        >
          <div className="modal-panel">
            <div className="modal-header">
              <div>
                <h2 id="edit-perk-card-title" className="modal-title">
                  Edit Card Settings
                </h2>
                <div className="card-meta">{editingCard.card_name}</div>
              </div>
              <button
                type="button"
                className="icon-btn"
                aria-label="Close"
                onClick={() => setEditingCard(null)}
                disabled={editCardSaving}
              >
                <X size={17} />
              </button>
            </div>

            <form onSubmit={handleSaveCard}>
              <div className="form-field">
                <label htmlFor="edit-card-name-input" className="form-label">
                  Card Name
                </label>
                <input
                  id="edit-card-name-input"
                  className="input"
                  value={editCardName}
                  onChange={(e) => setEditCardName(e.target.value)}
                  required
                />
              </div>

              <div className="perk-form-two-col">
                <div className="form-field">
                  <label htmlFor="edit-card-fee-input" className="form-label">
                    Annual Fee ($)
                  </label>
                  <input
                    id="edit-card-fee-input"
                    type="number"
                    min="0"
                    step="0.01"
                    className="input"
                    value={editCardFee}
                    onChange={(e) => setEditCardFee(e.target.value)}
                  />
                </div>
                <div className="form-field">
                  <label htmlFor="edit-card-renewal-month" className="form-label">
                    Renewal Month
                  </label>
                  <select
                    id="edit-card-renewal-month"
                    className="select"
                    value={editCardRenewalMonth}
                    onChange={(e) => setEditCardRenewalMonth(Number(e.target.value))}
                  >
                    {MONTHS.map((m, idx) => (
                      <option key={m} value={idx + 1}>
                        {m}
                      </option>
                    ))}
                  </select>
                </div>
              </div>

              <div className="form-field">
                <label htmlFor="edit-card-renewal-day" className="form-label">
                  Renewal Day (1–31)
                </label>
                <input
                  id="edit-card-renewal-day"
                  type="number"
                  min="1"
                  max="31"
                  className="input"
                  value={editCardRenewalDay}
                  onChange={(e) => setEditCardRenewalDay(Math.min(31, Math.max(1, Number(e.target.value) || 1)))}
                />
              </div>

              <div className="form-field">
                <label htmlFor="edit-card-account-select" className="form-label">
                  Linked Credit Card Account
                </label>
                <select
                  id="edit-card-account-select"
                  className="select"
                  value={editCardAccountId}
                  onChange={(e) => setEditCardAccountId(e.target.value)}
                >
                  <option value="">None (manual tracking only)</option>
                  {creditAccounts.map((acc) => (
                    <option key={acc.id} value={acc.id}>
                      {acc.institution_name} — {acc.name} ••{acc.mask}
                    </option>
                  ))}
                </select>
              </div>

              {editCardError && <div className="perk-error-box">{editCardError}</div>}

              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 8 }}>
                <button
                  type="button"
                  className="btn btn-secondary btn-sm"
                  style={{ color: 'var(--danger)' }}
                  disabled={editCardSaving}
                  onClick={() => void handleDeleteCard(editingCard)}
                >
                  <Trash2 size={13} />
                  Remove Card
                </button>
                <div style={{ display: 'flex', gap: 8 }}>
                  <button
                    type="button"
                    className="btn btn-secondary"
                    onClick={() => setEditingCard(null)}
                    disabled={editCardSaving}
                  >
                    Cancel
                  </button>
                  <button
                    id="save-edit-card-btn"
                    type="submit"
                    className="btn btn-primary"
                    disabled={editCardSaving}
                  >
                    {editCardSaving ? 'Saving…' : 'Save'}
                  </button>
                </div>
              </div>
            </form>
          </div>
        </div>
      )}

      {/* Add Custom Perk Modal */}
      {addingPerkForCard && (
        <div
          id="add-perk-item-modal"
          className="overlay"
          role="dialog"
          aria-modal="true"
          aria-labelledby="add-perk-item-title"
          onClick={(e) => {
            if (e.target === e.currentTarget && !newPerkSaving) setAddingPerkForCard(null);
          }}
        >
          <div className="modal-panel">
            <div className="modal-header">
              <div>
                <h2 id="add-perk-item-title" className="modal-title">
                  Add Custom Perk
                </h2>
                <div className="card-meta">{addingPerkForCard.card_name}</div>
              </div>
              <button
                type="button"
                className="icon-btn"
                aria-label="Close"
                onClick={() => setAddingPerkForCard(null)}
                disabled={newPerkSaving}
              >
                <X size={17} />
              </button>
            </div>

            <form onSubmit={handleCreatePerk}>
              <div className="form-field">
                <label htmlFor="new-perk-name" className="form-label">
                  Perk Name
                </label>
                <input
                  id="new-perk-name"
                  className="input"
                  placeholder="e.g., Dining Credit"
                  value={newPerkName}
                  onChange={(e) => setNewPerkName(e.target.value)}
                  required
                />
              </div>

              <div className="perk-form-two-col">
                <div className="form-field">
                  <label htmlFor="new-perk-amount" className="form-label">
                    Allowance per Period ($)
                  </label>
                  <input
                    id="new-perk-amount"
                    type="number"
                    min="0.01"
                    step="0.01"
                    className="input"
                    placeholder="50"
                    value={newPerkAmount}
                    onChange={(e) => setNewPerkAmount(e.target.value)}
                    required
                  />
                </div>
                <div className="form-field">
                  <label htmlFor="new-perk-cadence" className="form-label">
                    Reset Cadence
                  </label>
                  <select
                    id="new-perk-cadence"
                    className="select"
                    value={newPerkCadence}
                    onChange={(e) => setNewPerkCadence(e.target.value as PerkCadence)}
                  >
                    {CADENCE_OPTIONS.map((opt) => (
                      <option key={opt.value} value={opt.value}>
                        {opt.label}
                      </option>
                    ))}
                  </select>
                </div>
              </div>

              <div className="form-field">
                <label htmlFor="new-perk-mode" className="form-label">
                  Tracking Mode
                </label>
                <select
                  id="new-perk-mode"
                  className="select"
                  value={newPerkMode}
                  onChange={(e) => setNewPerkMode(e.target.value as PerkTrackingMode)}
                >
                  <option value="hybrid">Auto-match statement credits + manual override</option>
                  <option value="manual">Manual check-off only (in-app credits)</option>
                </select>
              </div>

              {newPerkMode === 'hybrid' && (
                <div className="form-field">
                  <label htmlFor="new-perk-keywords" className="form-label">
                    Match Keywords (comma-separated)
                  </label>
                  <input
                    id="new-perk-keywords"
                    className="input"
                    placeholder="e.g., resy, saks, grubhub"
                    value={newPerkKeywords}
                    onChange={(e) => setNewPerkKeywords(e.target.value)}
                  />
                </div>
              )}

              <div className="form-field">
                <label htmlFor="new-perk-desc" className="form-label">
                  Description (optional)
                </label>
                <input
                  id="new-perk-desc"
                  className="input"
                  placeholder="Terms or enrollment reminder"
                  value={newPerkDesc}
                  onChange={(e) => setNewPerkDesc(e.target.value)}
                />
              </div>

              {newPerkError && <div className="perk-error-box">{newPerkError}</div>}

              <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 8 }}>
                <button
                  type="button"
                  className="btn btn-secondary"
                  onClick={() => setAddingPerkForCard(null)}
                  disabled={newPerkSaving}
                >
                  Cancel
                </button>
                <button
                  id="submit-add-perk-btn"
                  type="submit"
                  className="btn btn-primary"
                  disabled={newPerkSaving}
                >
                  {newPerkSaving ? 'Adding…' : 'Add Perk'}
                </button>
              </div>
            </form>
          </div>
        </div>
      )}

      {/* Perk Detail / Log Usage / Edit Settings Sheet */}
      {activePerk && (
        <div
          id="perk-detail-modal"
          className="overlay"
          role="dialog"
          aria-modal="true"
          aria-labelledby="perk-detail-title"
          onClick={(e) => {
            if (e.target === e.currentTarget && !perkSheetSaving) setActivePerk(null);
          }}
        >
          <div className="modal-panel">
            <div className="modal-header">
              <div>
                <h2 id="perk-detail-title" className="modal-title">
                  {activePerk.name}
                </h2>
                <div className="card-meta">
                  {activePerk.card_name} • {activePerk.period_label}
                </div>
              </div>
              <button
                type="button"
                className="icon-btn"
                aria-label="Close"
                onClick={() => setActivePerk(null)}
                disabled={perkSheetSaving}
              >
                <X size={17} />
              </button>
            </div>

            {activePerk.description && (
              <p className="perk-detail-desc">{activePerk.description}</p>
            )}

            <div className="perk-detail-summary">
              <div>
                <div className="card-meta">Current Period Used</div>
                <div className="perk-detail-big tabular">
                  {formatCurrency(activePerk.used_amount)}{' '}
                  <span>/ {formatCurrency(activePerk.allowance)}</span>
                </div>
              </div>
              <div style={{ textAlign: 'right' }}>
                <div className="card-meta">YTD Redeemed</div>
                <div className="perk-detail-ytd tabular income-val-pos">
                  {formatCurrency(activePerk.ytd_redeemed)}
                </div>
              </div>
            </div>

            {activePerk.matched_transactions.length > 0 && (
              <div className="perk-matched-box">
                <div className="perk-matched-box-title">
                  Auto-Matched Statement Credits ({activePerk.matched_transactions.length})
                </div>
                {activePerk.matched_transactions.map((m) => (
                  <div key={m.id} className="perk-matched-tx-row">
                    <div>
                      <div className="perk-matched-tx-name">
                        {m.merchant_name}
                        {m.is_paired_offset && (
                          <span className="pill pill-paired" style={{ marginLeft: 6 }}>
                            Paired Offset
                          </span>
                        )}
                      </div>
                      <div className="card-meta">{formatShortDate(m.date)}</div>
                    </div>
                    <span className="tabular income-val-pos" style={{ fontWeight: 700 }}>
                      +{formatCurrency(m.credited_value)}
                    </span>
                  </div>
                ))}
              </div>
            )}

            <div className="segmented" style={{ marginBottom: 14, width: '100%' }}>
              <button
                type="button"
                className={`segmented-btn ${!editPerkModeOpen ? 'active' : ''}`}
                style={{ flex: 1 }}
                onClick={() => setEditPerkModeOpen(false)}
              >
                Log Usage
              </button>
              <button
                id="perk-detail-settings-tab"
                type="button"
                className={`segmented-btn ${editPerkModeOpen ? 'active' : ''}`}
                style={{ flex: 1 }}
                onClick={() => setEditPerkModeOpen(true)}
              >
                Perk Settings
              </button>
            </div>

            {perkSheetError && <div className="perk-error-box">{perkSheetError}</div>}

            {!editPerkModeOpen ? (
              <form onSubmit={handleSaveManualUsage}>
                <div className="form-field">
                  <label htmlFor="perk-usage-amount-input" className="form-label">
                    Amount Used in {activePerk.period_label} ($)
                  </label>
                  <input
                    id="perk-usage-amount-input"
                    type="number"
                    min="0"
                    step="0.01"
                    className="input"
                    value={usageAmountInput}
                    onChange={(e) => setUsageAmountInput(e.target.value)}
                  />
                </div>
                <div className="form-field">
                  <label htmlFor="perk-usage-note-input" className="form-label">
                    Note (optional)
                  </label>
                  <input
                    id="perk-usage-note-input"
                    className="input"
                    placeholder="e.g., Uber Eats order, dinner at Resy spot"
                    value={usageNoteInput}
                    onChange={(e) => setUsageNoteInput(e.target.value)}
                  />
                </div>
                <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 8 }}>
                  {activePerk.usage_source === 'manual' ? (
                    <button
                      id="perk-reset-override-btn"
                      type="button"
                      className="btn btn-secondary btn-sm"
                      disabled={perkSheetSaving}
                      onClick={() => void handleResetUsageToAuto()}
                    >
                      <RotateCcw size={13} />
                      Reset to Auto
                    </button>
                  ) : (
                    <span />
                  )}
                  <div style={{ display: 'flex', gap: 8 }}>
                    <button
                      type="button"
                      className="btn btn-secondary"
                      onClick={() => setActivePerk(null)}
                      disabled={perkSheetSaving}
                    >
                      Cancel
                    </button>
                    <button
                      id="save-perk-usage-btn"
                      type="submit"
                      className="btn btn-primary"
                      disabled={perkSheetSaving}
                    >
                      {perkSheetSaving ? 'Saving…' : 'Save Usage'}
                    </button>
                  </div>
                </div>
              </form>
            ) : (
              <form onSubmit={handleSavePerkSettings}>
                <div className="form-field">
                  <label htmlFor="edit-perk-name" className="form-label">
                    Perk Name
                  </label>
                  <input
                    id="edit-perk-name"
                    className="input"
                    value={editPerkName}
                    onChange={(e) => setEditPerkName(e.target.value)}
                    required
                  />
                </div>

                <div className="perk-form-two-col">
                  <div className="form-field">
                    <label htmlFor="edit-perk-amount" className="form-label">
                      Allowance ($)
                    </label>
                    <input
                      id="edit-perk-amount"
                      type="number"
                      min="0.01"
                      step="0.01"
                      className="input"
                      value={editPerkAmount}
                      onChange={(e) => setEditPerkAmount(e.target.value)}
                      required
                    />
                  </div>
                  <div className="form-field">
                    <label htmlFor="edit-perk-cadence" className="form-label">
                      Cadence
                    </label>
                    <select
                      id="edit-perk-cadence"
                      className="select"
                      value={editPerkCadence}
                      onChange={(e) => setEditPerkCadence(e.target.value as PerkCadence)}
                    >
                      {CADENCE_OPTIONS.map((opt) => (
                        <option key={opt.value} value={opt.value}>
                          {opt.label}
                        </option>
                      ))}
                    </select>
                  </div>
                </div>

                <div className="form-field">
                  <label htmlFor="edit-perk-tracking" className="form-label">
                    Tracking Mode
                  </label>
                  <select
                    id="edit-perk-tracking"
                    className="select"
                    value={editPerkTracking}
                    onChange={(e) => setEditPerkTracking(e.target.value as PerkTrackingMode)}
                  >
                    <option value="hybrid">Auto-match statement credits + manual override</option>
                    <option value="manual">Manual check-off only</option>
                  </select>
                </div>

                {editPerkTracking === 'hybrid' && (
                  <div className="form-field">
                    <label htmlFor="edit-perk-keywords" className="form-label">
                      Auto-Match Keywords (comma-separated)
                    </label>
                    <input
                      id="edit-perk-keywords"
                      className="input"
                      value={editPerkKeywords}
                      onChange={(e) => setEditPerkKeywords(e.target.value)}
                    />
                  </div>
                )}

                <div className="form-field">
                  <label className="toggle-label">
                    <input
                      id="edit-perk-active-checkbox"
                      type="checkbox"
                      checked={editPerkActive}
                      onChange={(e) => setEditPerkActive(e.target.checked)}
                    />
                    <span>Active (include in ROI & Expiring Soon alerts)</span>
                  </label>
                </div>

                <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 8 }}>
                  <button
                    type="button"
                    className="btn btn-secondary btn-sm"
                    style={{ color: 'var(--danger)' }}
                    disabled={perkSheetSaving}
                    onClick={() => void handleDeletePerk()}
                  >
                    <Trash2 size={13} />
                    Delete
                  </button>
                  <div style={{ display: 'flex', gap: 8 }}>
                    <button
                      type="button"
                      className="btn btn-secondary"
                      onClick={() => setActivePerk(null)}
                      disabled={perkSheetSaving}
                    >
                      Cancel
                    </button>
                    <button
                      id="save-perk-settings-btn"
                      type="submit"
                      className="btn btn-primary"
                      disabled={perkSheetSaving}
                    >
                      {perkSheetSaving ? 'Saving…' : 'Save Settings'}
                    </button>
                  </div>
                </div>
              </form>
            )}
          </div>
        </div>
      )}
    </section>
  );
}
