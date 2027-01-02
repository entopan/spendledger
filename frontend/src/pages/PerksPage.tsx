import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  Calendar,
  Check,
  ChevronDown,
  ChevronRight,
  Clock,
  CreditCard,
  Gift,
  Link2,
  Pencil,
  Plus,
  RotateCcw,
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
  PerkCyclePeriod,
  PerkPeriodMode,
  PerksDashboardResponse,
  PerksQueryParams,
  PerkTrackingMode,
} from '../types/finance';
import {
  formatReadableDateRange,
  getCurrentYearStartIso,
  getTodayLocalIso,
} from '../utils/dateRange';

interface PerksPageProps {
  institutions: Institution[];
  refreshKey: number;
  onDataLoaded?: (dash: PerksDashboardResponse) => void;
  onNotify: (msg: string) => void;
}

type StatusFilter = 'all' | 'available' | 'used' | 'expiring';
type CardMetallicFinish = 'platinum' | 'sapphire' | 'bilt' | 'gold' | 'graphite';

const CADENCE_OPTIONS: { value: PerkCadence; label: string }[] = [
  { value: 'monthly', label: 'Monthly' },
  { value: 'quarterly', label: 'Quarterly' },
  { value: 'semiannual', label: 'Semi-Annual (Jan–Jun / Jul–Dec)' },
  { value: 'annual_calendar', label: 'Annual (Calendar Year)' },
  { value: 'annual_anniversary', label: 'Annual (Billable / Card Anniversary)' },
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

const MONTHS_SHORT = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];

function formatPerkMoney(value: number): string {
  const abs = Math.abs(value);
  const hasCents = Math.abs(abs - Math.round(abs)) > 0.005;
  const formatted = abs.toLocaleString('en-US', {
    minimumFractionDigits: hasCents ? 2 : 0,
    maximumFractionDigits: hasCents ? 2 : 0,
  });
  return `${value < 0 ? '-$' : '$'}${formatted}`;
}

function detectPerkCardFinish(card: CardPerkProfile): CardMetallicFinish {
  const label = `${card.template_id} ${card.card_name} ${card.issuer}`.toLowerCase();
  if (label.includes('bilt')) return 'bilt';
  if (label.includes('platinum') || label.includes('amex') || label.includes('american express')) {
    return 'platinum';
  }
  if (label.includes('gold')) return 'gold';
  if (label.includes('sapphire') || label.includes('chase') || label.includes('venture') || label.includes('citi')) {
    return 'sapphire';
  }
  return 'graphite';
}

function shortCardChipName(name: string): string {
  return name.replace(/^Chase\s+/i, '').trim() || name;
}

function guessMatchingAccount(template: CardPerkTemplate, creditAccounts: Account[]): string {
  const tplName = `${template.template_id} ${template.card_name} ${template.issuer}`.toLowerCase();
  for (const acc of creditAccounts) {
    const accLabel = `${acc.name} ${acc.institution_name}`.toLowerCase();
    if (tplName.includes('platinum') && accLabel.includes('platinum')) return acc.id;
    if (tplName.includes('reserve') && (accLabel.includes('reserve') || accLabel.includes('sapphire'))) {
      return acc.id;
    }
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
  const [refreshing, setRefreshing] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [busyPerkId, setBusyPerkId] = useState<string | null>(null);

  // Date range / year selection state (YTD, 2026, 2025, ..., Custom)
  const [dateMode, setDateMode] = useState<PerkPeriodMode>('ytd');
  const [selectedYear, setSelectedYear] = useState<number>(() => new Date().getFullYear() - 1);
  const [customStartDate, setCustomStartDate] = useState<string>(() => getCurrentYearStartIso());
  const [customEndDate, setCustomEndDate] = useState<string>(() => getTodayLocalIso());
  const [customPickerOpen, setCustomPickerOpen] = useState(false);
  const [hasCustomizedRange, setHasCustomizedRange] = useState(false);

  const [selectedCardId, setSelectedCardId] = useState<string | null>(null);
  const [statusFilter, setStatusFilter] = useState<StatusFilter>('all');
  const [expandedHiddenCards, setExpandedHiddenCards] = useState<Record<string, boolean>>({});
  const carouselRef = useRef<HTMLDivElement | null>(null);
  const snapTimerRef = useRef<number | null>(null);
  const programmaticScrollRef = useRef(false);
  const loadSeqRef = useRef(0);
  const templatesLoadedRef = useRef(false);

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
  const [usagePeriodKey, setUsagePeriodKey] = useState<string>('');
  const [usagePeriodLabel, setUsagePeriodLabel] = useState<string>('');
  const [usagePeriodAllowance, setUsagePeriodAllowance] = useState<number>(0);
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

  const activeQuery = useMemo<PerksQueryParams | undefined>(() => {
    if (dateMode === 'year') {
      return { year: selectedYear };
    }
    if (dateMode === 'custom') {
      if (!customStartDate && !customEndDate) return undefined;
      if (customStartDate && customEndDate && customStartDate > customEndDate) return undefined;
      return {
        start_date: customStartDate || undefined,
        end_date: customEndDate || undefined,
      };
    }
    return undefined;
  }, [dateMode, selectedYear, customStartDate, customEndDate]);

  const [defaultYearOptions] = useState<number[]>(() => {
    const y = new Date().getFullYear();
    return [y - 1, y - 2, y - 3].filter((yr) => yr >= 2000);
  });

  const yearOptions = useMemo(() => {
    if (dashboard?.available_years && dashboard.available_years.length > 0) {
      return dashboard.available_years;
    }
    return defaultYearOptions;
  }, [dashboard, defaultYearOptions]);

  const customRangeLabel = useMemo(
    () => formatReadableDateRange(customStartDate, customEndDate),
    [customStartDate, customEndDate]
  );

  const handleSelectYtd = () => {
    setDateMode('ytd');
    setCustomPickerOpen(false);
  };

  const handleSelectYear = (yr: number) => {
    setDateMode('year');
    setSelectedYear(yr);
    setCustomPickerOpen(false);
  };

  const handleToggleCustom = () => {
    if (dateMode !== 'custom') {
      if (!hasCustomizedRange && dashboard?.start_date && dashboard?.end_date) {
        setCustomStartDate(dashboard.start_date);
        setCustomEndDate(dashboard.end_date);
      }
      setDateMode('custom');
      setCustomPickerOpen(true);
    } else {
      setCustomPickerOpen((open) => !open);
    }
  };

  const handleCustomStartChange = (value: string) => {
    setHasCustomizedRange(true);
    setCustomStartDate(value);
    if (value && customEndDate && value > customEndDate) {
      setCustomEndDate(value);
    }
  };

  const handleCustomEndChange = (value: string) => {
    setHasCustomizedRange(true);
    setCustomEndDate(value);
    if (value && customStartDate && value < customStartDate) {
      setCustomStartDate(value);
    }
  };

  const applyDashboard = useCallback(
    (next: PerksDashboardResponse, focusCardId?: string) => {
      setDashboard(next);
      if (next.period_mode === 'ytd') {
        onDataLoaded?.(next);
      }
      if (next.is_historical) {
        setStatusFilter((prev) => (prev === 'expiring' ? 'all' : prev));
      }
      setSelectedCardId((prev) => {
        if (focusCardId && next.cards.some((c) => c.id === focusCardId)) return focusCardId;
        if (prev && next.cards.some((c) => c.id === prev)) return prev;
        return next.cards[0]?.id ?? null;
      });
    },
    [onDataLoaded]
  );

  const loadData = useCallback(async () => {
    if (dateMode === 'custom') {
      if (!customStartDate && !customEndDate) return;
      if (customStartDate && customEndDate && customStartDate > customEndDate) return;
    }
    const seq = ++loadSeqRef.current;
    setError(null);
    if (templatesLoadedRef.current) {
      setRefreshing(true);
    }
    try {
      if (!templatesLoadedRef.current) {
        const [dash, tpls] = await Promise.all([
          api.getPerks(activeQuery),
          api.getPerkTemplates(),
        ]);
        if (seq !== loadSeqRef.current) return;
        templatesLoadedRef.current = true;
        setTemplates(tpls);
        applyDashboard(dash);
      } else {
        const dash = await api.getPerks(activeQuery);
        if (seq !== loadSeqRef.current) return;
        applyDashboard(dash);
      }
    } catch (err) {
      if (seq !== loadSeqRef.current) return;
      setError(err instanceof Error ? err.message : 'Failed to load credit card perks.');
    } finally {
      if (seq === loadSeqRef.current) {
        setLoading(false);
        setRefreshing(false);
      }
    }
  }, [activeQuery, applyDashboard, customEndDate, customStartDate, dateMode]);

  useEffect(() => {
    void loadData();
  }, [loadData, refreshKey]);

  const selectedCard = useMemo<CardPerkProfile | null>(() => {
    if (!dashboard || dashboard.cards.length === 0) return null;
    return dashboard.cards.find((c) => c.id === selectedCardId) ?? dashboard.cards[0];
  }, [dashboard, selectedCardId]);

  const handleSelectCard = useCallback((cardId: string) => {
    setSelectedCardId(cardId);
    setStatusFilter('all');
    const el = carouselRef.current;
    if (!el) return;
    const slot = el.querySelector<HTMLElement>(`[data-spatial-card="${cardId}"]`);
    if (slot) {
      programmaticScrollRef.current = true;
      const targetLeft = slot.offsetLeft - (el.clientWidth - slot.clientWidth) / 2;
      el.scrollTo({ left: Math.max(0, targetLeft), behavior: 'smooth' });
      window.setTimeout(() => {
        programmaticScrollRef.current = false;
      }, 320);
    }
  }, []);

  const handleCarouselScroll = () => {
    if (programmaticScrollRef.current) return;
    const el = carouselRef.current;
    if (!el) return;
    if (snapTimerRef.current) window.clearTimeout(snapTimerRef.current);
    snapTimerRef.current = window.setTimeout(() => {
      const center = el.scrollLeft + el.clientWidth / 2;
      let closestId: string | null = null;
      let minDist = Infinity;
      el.querySelectorAll<HTMLElement>('[data-spatial-card]').forEach((slot) => {
        const slotCenter = slot.offsetLeft + slot.clientWidth / 2;
        const dist = Math.abs(slotCenter - center);
        if (dist < minDist) {
          minDist = dist;
          closestId = slot.dataset.spatialCard ?? null;
        }
      });
      if (closestId && closestId !== selectedCard?.id) {
        setSelectedCardId(closestId);
        setStatusFilter('all');
      }
    }, 130);
  };

  useEffect(() => {
    return () => {
      if (snapTimerRef.current) window.clearTimeout(snapTimerRef.current);
    };
  }, []);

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
    const existingIds = new Set(dashboard?.cards.map((c) => c.id) ?? []);
    try {
      const fee = Math.max(0, Number.parseFloat(newCardFee || '0') || 0);
      const next = await api.createPerkCard(
        {
          template_id: selectedTemplateId,
          card_name: newCardName.trim() || undefined,
          account_id: newCardAccountId || null,
          annual_fee: fee,
          renewal_month: newCardRenewalMonth,
          renewal_day: newCardRenewalDay,
        },
        activeQuery
      );
      const added = next.cards.find((c) => !existingIds.has(c.id));
      applyDashboard(next, added?.id);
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
      const next = await api.updatePerkCard(
        editingCard.id,
        {
          card_name: editCardName.trim() || editingCard.card_name,
          annual_fee: fee,
          account_id: editCardAccountId || null,
          clear_account: !editCardAccountId,
          renewal_month: editCardRenewalMonth,
          renewal_day: editCardRenewalDay,
        },
        activeQuery
      );
      applyDashboard(next, editingCard.id);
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
      const next = await api.deletePerkCard(card.id, activeQuery);
      applyDashboard(next);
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
      const next = await api.createCardPerk(
        addingPerkForCard.id,
        {
          name: newPerkName.trim(),
          description: newPerkDesc.trim(),
          amount: amt,
          cadence: newPerkCadence,
          tracking_mode: newPerkMode,
          match_keywords: kws,
          match_sign: 'credit',
        },
        activeQuery
      );
      applyDashboard(next, addingPerkForCard.id);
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
    setUsagePeriodKey(perk.period_key);
    setUsagePeriodLabel(perk.period_label);
    setUsagePeriodAllowance(perk.allowance);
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

  const handleSelectDetailPeriod = (seg: PerkCyclePeriod) => {
    if (seg.is_future) return;
    setUsagePeriodKey(seg.period_key);
    setUsagePeriodLabel(seg.period_label);
    setUsagePeriodAllowance(seg.allowance);
    setUsageAmountInput(seg.used_amount > 0 ? String(seg.used_amount) : String(seg.allowance));
    if (activePerk && seg.period_key === activePerk.period_key) {
      setUsageNoteInput(activePerk.manual_note || '');
    } else {
      setUsageNoteInput('');
    }
  };

  const handleQuickToggleUsed = async (perk: CardPerk) => {
    if (busyPerkId) return;
    setBusyPerkId(perk.id);
    try {
      if (perk.usage_source === 'manual' && perk.status === 'used') {
        const next = await api.setPerkUsage(
          perk.id,
          {
            period_key: perk.period_key,
            clear_override: true,
          },
          activeQuery
        );
        applyDashboard(next);
        onNotify(`Reset "${perk.name}" for ${perk.period_label}.`);
      } else {
        const next = await api.setPerkUsage(
          perk.id,
          {
            period_key: perk.period_key,
            is_marked_used: true,
          },
          activeQuery
        );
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
    const targetKey = usagePeriodKey || activePerk.period_key;
    const targetMax = usagePeriodAllowance || activePerk.allowance;
    const targetLbl = usagePeriodLabel || activePerk.period_label;
    setPerkSheetSaving(true);
    setPerkSheetError(null);
    try {
      const next = await api.setPerkUsage(
        activePerk.id,
        {
          period_key: targetKey,
          manual_amount: amt,
          note: usageNoteInput.trim(),
        },
        activeQuery
      );
      applyDashboard(next);
      setActivePerk(null);
      onNotify(`Logged ${formatCurrency(Math.min(amt, targetMax))} for "${activePerk.name}" (${targetLbl}).`);
    } catch (err) {
      setPerkSheetError(err instanceof Error ? err.message : 'Failed to log usage.');
    } finally {
      setPerkSheetSaving(false);
    }
  };

  const handleResetUsageToAuto = async () => {
    if (!activePerk) return;
    const targetKey = usagePeriodKey || activePerk.period_key;
    setPerkSheetSaving(true);
    setPerkSheetError(null);
    try {
      const next = await api.setPerkUsage(
        activePerk.id,
        {
          period_key: targetKey,
          clear_override: true,
        },
        activeQuery
      );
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
      const next = await api.updateCardPerk(
        activePerk.id,
        {
          name: editPerkName.trim(),
          description: editPerkDesc.trim(),
          amount: amt,
          cadence: editPerkCadence,
          tracking_mode: editPerkTracking,
          match_keywords: kws,
          is_active: editPerkActive,
        },
        activeQuery
      );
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
      const next = await api.deleteCardPerk(activePerk.id, activeQuery);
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

  const filterPerk = (p: CardPerk): boolean => {
    if (statusFilter === 'available') return p.status !== 'used';
    if (statusFilter === 'used') return p.status === 'used';
    if (statusFilter === 'expiring') return p.is_expiring_soon;
    return true;
  };

  const renderCycleSegments = (
    perk: CardPerk,
    interactive?: {
      selectedKey: string;
      onSelect: (seg: PerkCyclePeriod) => void;
    }
  ) => {
    const segs = perk.cycle_periods ?? [];
    if (segs.length <= 1) {
      const pct = segs.length === 1 ? perk.cycle_percent : perk.usage_percent;
      const usedVal = segs.length === 1 ? perk.cycle_used : perk.used_amount;
      const barColor =
        perk.status === 'used'
          ? 'var(--checking-color)'
          : perk.is_expiring_soon
            ? 'var(--warn-ink)'
            : 'var(--credit-color)';
      return (
        <div className="progress-track" style={{ marginTop: 9 }}>
          <div
            className="progress-fill"
            style={{
              width: `${Math.max(pct, usedVal > 0 ? 4 : 0)}%`,
              background: barColor,
            }}
          />
        </div>
      );
    }

    if (segs.length <= 4 || (perk.cadence !== 'monthly' && segs.length <= 8)) {
      const blockCols = Math.min(4, segs.length);
      return (
        <div
          className="perk-cycle-blocks"
          style={{ gridTemplateColumns: `repeat(${blockCols}, minmax(0, 1fr))` }}
        >
          {segs.map((seg) => {
            const isSelected = interactive ? interactive.selectedKey === seg.period_key : false;
            const segState =
              seg.is_current && perk.is_expiring_soon && seg.status !== 'used'
                ? 'expiring'
                : seg.status;
            const statusText =
              seg.status === 'used'
                ? `✓ ${formatPerkMoney(seg.used_amount)}`
                : seg.is_future
                  ? 'Soon'
                  : seg.status === 'missed'
                    ? '—'
                    : `${formatPerkMoney(seg.used_amount)}/${formatPerkMoney(seg.allowance)}`;

            if (interactive && !seg.is_future) {
              return (
                <button
                  key={seg.period_key}
                  type="button"
                  className={`perk-cycle-block state-${segState} ${seg.is_current ? 'is-current' : ''} ${isSelected ? 'is-selected' : ''} is-interactive`}
                  onClick={() => interactive.onSelect(seg)}
                >
                  <span className="perk-cycle-block-lbl">{seg.short_label}</span>
                  <span className="perk-cycle-block-val tabular">{statusText}</span>
                </button>
              );
            }

            return (
              <div
                key={seg.period_key}
                className={`perk-cycle-block state-${segState} ${seg.is_current ? 'is-current' : ''}`}
                title={`${seg.period_label}: ${formatPerkMoney(seg.used_amount)} / ${formatPerkMoney(seg.allowance)}`}
              >
                <span className="perk-cycle-block-lbl">{seg.short_label}</span>
                <span className="perk-cycle-block-val tabular">{statusText}</span>
              </div>
            );
          })}
        </div>
      );
    }

    // Monthly (or >8 periods) compact micro-bar strip
    const monthCols = Math.min(12, segs.length);
    return (
      <div
        className="perk-cycle-months"
        style={{ gridTemplateColumns: `repeat(${monthCols}, minmax(0, 1fr))` }}
      >
        {segs.map((seg) => {
          const isSelected = interactive ? interactive.selectedKey === seg.period_key : false;
          const segState =
            seg.is_current && perk.is_expiring_soon && seg.status !== 'used'
              ? 'expiring'
              : seg.status;
          const title = `${seg.period_label}: ${
            seg.is_future
              ? 'Upcoming'
              : `${formatPerkMoney(seg.used_amount)} / ${formatPerkMoney(seg.allowance)}`
          }`;

          if (interactive && !seg.is_future) {
            return (
              <button
                key={seg.period_key}
                type="button"
                title={title}
                className={`perk-month-cell state-${segState} ${seg.is_current ? 'is-current' : ''} ${isSelected ? 'is-selected' : ''} is-interactive`}
                onClick={() => interactive.onSelect(seg)}
              >
                <span className="perk-month-bar" />
                <span className="perk-month-lbl">{seg.short_label}</span>
              </button>
            );
          }

          return (
            <div
              key={seg.period_key}
              title={title}
              className={`perk-month-cell state-${segState} ${seg.is_current ? 'is-current' : ''}`}
            >
              <span className="perk-month-bar" />
              <span className="perk-month-lbl">{seg.short_label}</span>
            </div>
          );
        })}
      </div>
    );
  };

  const selectedActivePerks = selectedCard ? selectedCard.perks.filter((p) => p.is_active) : [];
  const selectedInactivePerks = selectedCard ? selectedCard.perks.filter((p) => !p.is_active) : [];
  const selectedFilteredPerks = selectedActivePerks.filter(filterPerk);
  const selectedAvailableCount = selectedActivePerks.filter((p) => p.status !== 'used').length;
  const selectedExpiringValue = selectedActivePerks
    .filter((p) => p.is_expiring_soon)
    .reduce((sum, p) => sum + p.remaining_amount, 0);
  const showHiddenForSelected = selectedCard ? Boolean(expandedHiddenCards[selectedCard.id]) : false;

  const isHistoricalView = Boolean(dashboard?.is_historical);
  const periodRedeemedLabel =
    dateMode === 'year'
      ? `${selectedYear} Redeemed`
      : dateMode === 'custom'
        ? 'Range Redeemed'
        : 'Whole-Cycle Redeemed';
  const periodUsedLabel =
    dateMode === 'year'
      ? `${selectedYear} Used`
      : dateMode === 'custom'
        ? 'Range Used'
        : 'Cycle Used';
  const selectedCardPotential = selectedCard
    ? selectedCard.period_potential > 0
      ? selectedCard.period_potential
      : selectedCard.annual_potential
    : 0;
  const selectedCardUnused = selectedCard
    ? Math.max(0, selectedCardPotential - selectedCard.ytd_redeemed)
    : 0;
  const headerSubtitle =
    dateMode === 'year'
      ? `${selectedYear} credit summary · Select a card below`
      : dateMode === 'custom'
        ? `${
            (dashboard?.period_mode === 'custom' && dashboard.start_date && dashboard.end_date
              ? formatReadableDateRange(dashboard.start_date, dashboard.end_date)
              : customRangeLabel) || 'Custom date range'
          } · Select a card below`
        : 'Whole-cycle credit tracking · Select a card below';

  return (
    <section>
      <div className="page-header">
        <div>
          <h1 className="page-title">Card Perks</h1>
          <p className="page-subtitle">{headerSubtitle}</p>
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

      {/* Perks Period & Custom Date Range Bar (YTD, 2026, 2025, ..., Custom) */}
      {dashboard && dashboard.cards.length > 0 && (
        <div className="date-range-bar perks-date-bar">
          <div
            className="date-presets-row swipe-presets-scroll"
            role="group"
            aria-label="Perks date range"
          >
            <span className="date-presets-icon" aria-hidden="true">
              <Calendar size={14} />
            </span>
            <button
              id="perks-date-ytd"
              type="button"
              className={`date-preset-chip ${dateMode === 'ytd' ? 'active' : ''}`}
              aria-pressed={dateMode === 'ytd'}
              onClick={handleSelectYtd}
            >
              YTD
            </button>
            {yearOptions.map((yr) => (
              <button
                key={yr}
                id={`perks-date-year-${yr}`}
                type="button"
                className={`date-preset-chip tabular ${
                  dateMode === 'year' && selectedYear === yr ? 'active' : ''
                }`}
                aria-pressed={dateMode === 'year' && selectedYear === yr}
                onClick={() => handleSelectYear(yr)}
              >
                {yr}
              </button>
            ))}
            <button
              id="perks-date-custom"
              type="button"
              className={`date-preset-chip ${dateMode === 'custom' ? 'active' : ''}`}
              aria-expanded={dateMode === 'custom' && customPickerOpen}
              onClick={handleToggleCustom}
            >
              Custom
            </button>
          </div>

          {dateMode === 'custom' && customPickerOpen ? (
            <div className="date-custom-grid">
              <label className="date-field">
                <span className="date-field-label">From</span>
                <input
                  id="perks-start-date"
                  type="date"
                  className="input date-input tabular"
                  value={customStartDate}
                  max={customEndDate || undefined}
                  onChange={(e) => handleCustomStartChange(e.target.value)}
                />
              </label>
              <label className="date-field">
                <span className="date-field-label">To</span>
                <input
                  id="perks-end-date"
                  type="date"
                  className="input date-input tabular"
                  value={customEndDate}
                  min={customStartDate || undefined}
                  onChange={(e) => handleCustomEndChange(e.target.value)}
                />
              </label>
              <div className="date-custom-footer">
                <span className="tabular">
                  {customRangeLabel || 'Pick a start and end date'}
                </span>
                <div className="date-active-actions">
                  <button
                    id="perks-reset-ytd-btn"
                    type="button"
                    className="date-link-btn"
                    onClick={handleSelectYtd}
                  >
                    Reset to YTD
                  </button>
                  <button
                    id="perks-custom-done-btn"
                    type="button"
                    className="date-link-btn"
                    onClick={() => setCustomPickerOpen(false)}
                  >
                    Done
                  </button>
                </div>
              </div>
            </div>
          ) : (
            dateMode === 'custom' && (
              <div className="date-active-row">
                <span className="date-active-label tabular">
                  {customRangeLabel || 'Select a custom range'}
                </span>
                <span className="date-active-actions">
                  <button
                    id="perks-edit-custom-dates-btn"
                    type="button"
                    className="date-link-btn"
                    onClick={() => setCustomPickerOpen(true)}
                  >
                    Edit
                  </button>
                  <button
                    id="perks-active-reset-ytd-btn"
                    type="button"
                    className="date-link-btn"
                    onClick={handleSelectYtd}
                  >
                    Reset
                  </button>
                </span>
              </div>
            )
          )}
        </div>
      )}

      {loading && !dashboard ? (
        <div className="card" style={{ padding: 36, textAlign: 'center', color: 'var(--ink-muted)' }}>
          Loading credit card perks…
        </div>
      ) : error && !dashboard ? (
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
            Pick your cards below to track whole-cycle credits (Calendar Year vs. Billable Year),
            auto-match statement credits, and measure annual fee ROI per card.
          </p>
          <div className="perks-quick-templates">
            {templates
              .filter((t) =>
                ['amex_platinum', 'chase_sapphire_reserve', 'bilt_obsidian', 'custom'].includes(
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
        <div className={`perks-spatial-wrap ${refreshing ? 'is-refetching' : ''}`}>
          {error && (
            <div className="perk-error-box" style={{ marginBottom: 4 }}>
              {error}
            </div>
          )}

          {/* Quick-Jump Card Chips (Mobile) */}
          {dashboard.cards.length > 1 && (
            <div className="spatial-card-chips" role="tablist" aria-label="Select credit card">
              {dashboard.cards.map((card) => {
                const isSelected = selectedCard?.id === card.id;
                return (
                  <button
                    key={`chip-${card.id}`}
                    id={`perk-chip-${card.id}`}
                    type="button"
                    role="tab"
                    aria-selected={isSelected}
                    className={`spatial-chip-btn ${isSelected ? 'active' : ''}`}
                    onClick={() => handleSelectCard(card.id)}
                  >
                    <span>{shortCardChipName(card.card_name)}</span>
                    {card.expiring_soon_count > 0 && (
                      <span className="spatial-chip-badge tabular">{card.expiring_soon_count}</span>
                    )}
                  </button>
                );
              })}
            </div>
          )}

          {/* Spatial Metallic Wallet Card Deck (Swipeable carousel on mobile, horizontal deck on desktop) */}
          <div
            ref={carouselRef}
            className="spatial-deck"
            onScroll={handleCarouselScroll}
            aria-label="Credit card wallet deck"
          >
            {dashboard.cards.map((card) => {
              const isSelected = selectedCard?.id === card.id;
              const finish = detectPerkCardFinish(card);
              const fillPct = Math.min(100, Math.max(card.ytd_redeemed > 0 ? 4 : 0, card.fee_offset_percent ?? 0));

              return (
                <div
                  key={card.id}
                  data-spatial-card={card.id}
                  className={`spatial-deck-slot ${isSelected ? 'active' : 'inactive'}`}
                >
                  <button
                    id={`perk-deck-card-${card.id}`}
                    type="button"
                    aria-pressed={isSelected}
                    className={`wallet-pass-tile finish-${finish} ${isSelected ? 'active' : 'inactive'}`}
                    onClick={() => handleSelectCard(card.id)}
                  >
                    <div className="wallet-pass-sheen" aria-hidden="true" />
                    <div className="wallet-pass-top">
                      <div className="wallet-pass-title-col">
                        <span className="wallet-pass-issuer">
                          {card.issuer || card.institution_name || 'Credit Card'}
                        </span>
                        <span className="wallet-pass-name">{card.card_name}</span>
                      </div>
                      <span className="wallet-pass-mask tabular">
                        <CreditCard size={14} />
                        {card.account_mask ? `••${card.account_mask}` : 'Manual'}
                      </span>
                    </div>

                    <div className="wallet-pass-bottom">
                      <div className="wallet-pass-metrics">
                        <div>
                          <div className="wallet-pass-metric-lbl">{periodRedeemedLabel}</div>
                          <div className="wallet-pass-amount tabular">
                            {formatPerkMoney(card.ytd_redeemed)}
                            {card.annual_fee > 0 && (
                              <span className="wallet-pass-fee">
                                {' '}
                                / {formatPerkMoney(card.annual_fee)} fee
                              </span>
                            )}
                          </div>
                        </div>

                        <div className="wallet-pass-pills">
                          {card.annual_fee > 0 && (
                            <span className="wallet-pass-pill tabular">
                              {formatSignedCurrency(card.net_value)} net
                            </span>
                          )}
                          {card.expiring_soon_count > 0 ? (
                            <span className="wallet-pass-pill wallet-pass-pill-warn tabular">
                              <Clock size={10} />
                              {card.expiring_soon_count} expiring
                            </span>
                          ) : (
                            <span className="wallet-pass-count tabular">
                              {card.used_perk_count}/{card.active_perk_count} used
                            </span>
                          )}
                        </div>
                      </div>

                      {card.annual_fee > 0 && (
                        <div className="wallet-pass-bar-track">
                          <div
                            className="wallet-pass-bar-fill"
                            style={{ width: `${fillPct}%` }}
                          />
                        </div>
                      )}
                    </div>
                  </button>
                </div>
              );
            })}

            <div className="spatial-deck-slot spatial-deck-add-slot">
              <button
                type="button"
                className="spatial-add-card-tile"
                onClick={() => openAddCardModal()}
              >
                <span className="spatial-add-icon">
                  <Plus size={16} />
                </span>
                <strong>Add Card</strong>
                <span>Card Presets</span>
              </button>
            </div>
          </div>

          {/* Spatial Dots (Mobile) */}
          {dashboard.cards.length > 1 && (
            <div className="spatial-dots" aria-hidden="true">
              {dashboard.cards.map((card) => (
                <button
                  key={`dot-${card.id}`}
                  type="button"
                  tabIndex={-1}
                  className={`spatial-dot ${selectedCard?.id === card.id ? 'active' : ''}`}
                  onClick={() => handleSelectCard(card.id)}
                />
              ))}
            </div>
          )}

          {/* Strictly Selected Card Workspace */}
          {selectedCard && (
            <div
              key={selectedCard.id}
              id={`perk-card-${selectedCard.id}`}
              className="selected-card-workspace"
            >
              {/* Selected Card Cycle Basis & Whole-Cycle ROI Summary */}
              <div className="card selected-card-summary">
                <div className="selected-card-summary-top">
                  <div style={{ minWidth: 0 }}>
                    <div className="selected-card-title-row">
                      <h2 className="selected-card-name">{selectedCard.card_name}</h2>
                      {selectedCard.cycle_summary && (
                        <span className="perk-cycle-summary-pill">
                          <Calendar size={11} />
                          {selectedCard.cycle_summary}
                        </span>
                      )}
                    </div>
                    <div className="selected-card-meta">
                      {selectedCard.account_name
                        ? `Linked to ${selectedCard.account_name} ••${selectedCard.account_mask}`
                        : 'Manual tracking (link card in Edit)'}{' '}
                      • Renews {MONTHS_SHORT[Math.max(0, selectedCard.renewal_month - 1)]}{' '}
                      {selectedCard.renewal_day}
                    </div>
                  </div>

                  <div className="selected-card-actions">
                    <button
                      id={`edit-perk-card-${selectedCard.id}`}
                      type="button"
                      className="btn btn-secondary btn-sm"
                      onClick={() => openEditCardModal(selectedCard)}
                    >
                      <Pencil size={13} />
                      Edit
                    </button>
                    <button
                      id={`add-perk-for-${selectedCard.id}`}
                      type="button"
                      className="btn btn-secondary btn-sm"
                      onClick={() => openAddPerkModal(selectedCard)}
                    >
                      <Plus size={13} />
                      Perk
                    </button>
                  </div>
                </div>

                <div className="selected-card-stats-grid tabular">
                  <div>
                    <span className="selected-stat-lbl">{periodUsedLabel}</span>
                    <div className="selected-stat-val">
                      {formatPerkMoney(selectedCard.ytd_redeemed)}
                      <span className="selected-stat-sub">
                        {' '}
                        / {formatPerkMoney(selectedCardPotential)}
                      </span>
                    </div>
                  </div>
                  <div>
                    <span className="selected-stat-lbl">
                      {isHistoricalView ? 'Unused' : 'Open Now'}
                    </span>
                    <div
                      className={`selected-stat-val ${
                        isHistoricalView ? '' : 'perk-val-credit'
                      }`}
                    >
                      {formatPerkMoney(
                        isHistoricalView ? selectedCardUnused : selectedCard.current_cycle_available
                      )}
                    </div>
                  </div>
                  <div>
                    <span className="selected-stat-lbl">Net vs Fee</span>
                    <div
                      className={`selected-stat-val ${
                        selectedCard.net_value >= 0 ? 'income-val-pos' : ''
                      }`}
                    >
                      {formatSignedCurrency(selectedCard.net_value)}
                    </div>
                  </div>
                  <div className="selected-stat-desktop-only">
                    <span className="selected-stat-lbl">Fee Offset</span>
                    <div className="selected-stat-val income-val-pos">
                      {selectedCard.fee_offset_percent !== null
                        ? `${selectedCard.fee_offset_percent}%`
                        : 'No fee'}
                    </div>
                  </div>
                </div>
              </div>

              {/* Card-Scoped Expiring Banner (ONLY for this selected card) */}
              {selectedCard.expiring_soon_count > 0 && (
                <button
                  id={`card-expiring-banner-${selectedCard.id}`}
                  type="button"
                  className="card-expiring-banner"
                  onClick={() =>
                    setStatusFilter((prev) => (prev === 'expiring' ? 'all' : 'expiring'))
                  }
                >
                  <div className="card-expiring-left">
                    <span className="card-expiring-icon" aria-hidden="true">
                      <Clock size={14} />
                    </span>
                    <div style={{ minWidth: 0 }}>
                      <div className="card-expiring-title">
                        {selectedCard.expiring_soon_count}{' '}
                        {selectedCard.expiring_soon_count === 1 ? 'perk' : 'perks'} expiring soon on{' '}
                        {shortCardChipName(selectedCard.card_name)}
                      </div>
                      <div className="card-expiring-sub tabular">
                        {formatPerkMoney(selectedExpiringValue)} unused in current period
                      </div>
                    </div>
                  </div>
                  <span className="card-expiring-cta">
                    {statusFilter === 'expiring' ? 'Show All' : 'Filter'}
                    <ChevronRight size={14} />
                  </span>
                </button>
              )}

              {/* Card-Scoped Status Filter */}
              <div className="perks-filter-strip">
                <div className="segmented" role="tablist" aria-label="Filter perk status">
                  {(
                    (isHistoricalView
                      ? [
                          ['all', `All (${selectedActivePerks.length})`],
                          ['available', `Unused (${selectedAvailableCount})`],
                          ['used', `Used (${selectedCard.used_perk_count})`],
                        ]
                      : [
                          ['all', `All (${selectedActivePerks.length})`],
                          ['available', `Open (${selectedAvailableCount})`],
                          ['expiring', `Expiring (${selectedCard.expiring_soon_count})`],
                          ['used', `Used (${selectedCard.used_perk_count})`],
                        ]) as [StatusFilter, string][]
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
                <span className="card-meta perks-desktop-hint">
                  Tap any perk to view cycle history or log usage
                </span>
              </div>

              {/* Grouped Inset List of ONLY Selected Card's Perks */}
              <div className="card perk-grouped-list">
                {selectedFilteredPerks.length === 0 ? (
                  <div className="perk-empty-list">
                    {selectedActivePerks.length === 0 ? (
                      'No active perks on this card yet. Tap + Perk to add one.'
                    ) : (
                      <>
                        No perks match this filter for <strong>{selectedCard.card_name}</strong>.{' '}
                        <button
                          type="button"
                          className="perk-link-btn"
                          onClick={() => setStatusFilter('all')}
                        >
                          Show all {selectedActivePerks.length}
                        </button>
                      </>
                    )}
                  </div>
                ) : (
                  <div className="perk-rows-list">
                    {selectedFilteredPerks.map((perk) => {
                      const isBusy = busyPerkId === perk.id;
                      const firstMatch = perk.matched_transactions[0] ?? null;
                      const periods = perk.cycle_periods ?? [];
                      const completedPeriods = periods.filter((s) => s.status === 'used').length;
                      const isAnniv = perk.cycle_type === 'anniversary';
                      const cycleBadgeText =
                        perk.cycle_type === 'anniversary'
                          ? 'Billable Yr'
                          : perk.cycle_type === 'multi_year'
                            ? `${perk.multi_year_interval}-Yr`
                            : 'Calendar Yr';
                      const curPeriodShort =
                        periods.find((s) => s.is_current)?.short_label || 'Used';
                      const isMultiPeriodNonYtd =
                        dashboard.period_mode !== 'ytd' && periods.length > 1;

                      return (
                        <div
                          key={perk.id}
                          id={`perk-row-${perk.id}`}
                          role="button"
                          tabIndex={0}
                          className={`perk-row-v2 ${perk.status === 'used' ? 'is-used' : ''}`}
                          onClick={() => openPerkDetail(perk)}
                          onKeyDown={(e) => {
                            if (e.target !== e.currentTarget) return;
                            if (e.key === 'Enter' || e.key === ' ') {
                              e.preventDefault();
                              openPerkDetail(perk);
                            }
                          }}
                        >
                          <div className="perk-row-v2-top">
                            <div className="perk-row-v2-info">
                              <div className="perk-row-title-group">
                                <span className="perk-row-name">{perk.name}</span>
                                <span
                                  className={`perk-cycle-badge ${
                                    isAnniv ? 'is-anniversary' : 'is-calendar'
                                  }`}
                                >
                                  <Calendar size={10} />
                                  {cycleBadgeText}
                                </span>
                                {perk.is_expiring_soon && (
                                  <span className="pill pill-pending tabular">
                                    <Clock size={10} style={{ marginRight: 3 }} />
                                    {perk.days_remaining === 0
                                      ? 'Today'
                                      : `${perk.days_remaining}d left`}
                                  </span>
                                )}
                              </div>

                              <div className="perk-row-meta">
                                <span className="tabular perk-current-window">
                                  {isMultiPeriodNonYtd
                                    ? perk.cycle_label
                                    : periods.length > 1
                                      ? `${perk.period_label}: ${formatPerkMoney(perk.used_amount)}/${formatPerkMoney(perk.allowance)}`
                                      : perk.period_label}
                                </span>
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

                            <div className="perk-row-v2-right">
                              <div className="perk-cycle-total tabular">
                                <div className="perk-cycle-total-main">
                                  <strong>{formatPerkMoney(perk.cycle_used)}</strong>
                                  <span className="perk-row-of">
                                    {' '}
                                    / {formatPerkMoney(perk.cycle_total || perk.annual_potential)}
                                  </span>
                                </div>
                                <div className="perk-cycle-total-sub">
                                  {periods.length > 1
                                    ? `${completedPeriods}/${periods.length} periods · ${Math.round(perk.cycle_percent)}%`
                                    : `${Math.round(perk.cycle_percent)}% of cycle`}
                                </div>
                              </div>

                              <div className="perk-row-action">
                                {isMultiPeriodNonYtd ? (
                                  perk.status === 'used' ? (
                                    <span className="pill pill-verified">
                                      {perk.usage_source === 'auto' ? 'Auto-Used ✓' : 'Used ✓'}
                                    </span>
                                  ) : (
                                    <button
                                      id={`perk-quick-log-${perk.id}`}
                                      type="button"
                                      className="btn btn-secondary btn-sm perk-toggle-btn"
                                      onClick={(e) => {
                                        e.stopPropagation();
                                        openPerkDetail(perk);
                                      }}
                                    >
                                      <Pencil size={11} />
                                      <span>Log</span>
                                    </button>
                                  )
                                ) : perk.status === 'used' && perk.usage_source === 'auto' ? (
                                  <span className="pill pill-verified">Auto-Used ✓</span>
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
                                    className="btn btn-primary btn-sm perk-mark-btn"
                                    disabled={isBusy}
                                    onClick={(e) => {
                                      e.stopPropagation();
                                      void handleQuickToggleUsed(perk);
                                    }}
                                  >
                                    <Check size={11} strokeWidth={2.6} />
                                    <span>
                                      {isBusy
                                        ? 'Saving…'
                                        : periods.length > 1 && periods.length <= 4
                                          ? `Mark ${curPeriodShort}`
                                          : 'Mark Used'}
                                    </span>
                                  </button>
                                )}
                              </div>
                            </div>
                          </div>

                          {/* Whole-Cycle Segmented Progress Track */}
                          {renderCycleSegments(perk)}
                        </div>
                      );
                    })}
                  </div>
                )}
              </div>

              {/* Hidden / Optional Perks for Selected Card */}
              {selectedInactivePerks.length > 0 && (
                <div className="card" style={{ padding: '10px 14px' }}>
                  <button
                    type="button"
                    className="card-disclosure-btn"
                    aria-expanded={showHiddenForSelected}
                    onClick={() =>
                      setExpandedHiddenCards((prev) => ({
                        ...prev,
                        [selectedCard.id]: !prev[selectedCard.id],
                      }))
                    }
                  >
                    <span className="card-disclosure-left">
                      <span className="card-disclosure-meta">
                        Hidden / Optional perks ({selectedInactivePerks.length})
                      </span>
                    </span>
                    <ChevronDown
                      size={15}
                      className={`disclosure-chevron ${showHiddenForSelected ? 'open' : ''}`}
                    />
                  </button>
                  {showHiddenForSelected && (
                    <div className="perk-rows-list" style={{ marginTop: 8 }}>
                      {selectedInactivePerks.map((perk) => (
                        <button
                          key={perk.id}
                          type="button"
                          className="perk-hidden-row"
                          onClick={() => openPerkDetail(perk)}
                        >
                          <span>{perk.name}</span>
                          <span className="card-meta tabular">
                            {formatPerkMoney(perk.amount)} • {perk.cadence_label}
                          </span>
                        </button>
                      ))}
                    </div>
                  )}
                </div>
              )}
            </div>
          )}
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
                  {activePerk.card_name} • {activePerk.cycle_label || activePerk.period_label}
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
                <div className="card-meta">
                  {dateMode === 'custom'
                    ? 'Range Used'
                    : dateMode === 'year'
                      ? `${selectedYear} Used`
                      : 'Whole Cycle Used'}
                </div>
                <div className="perk-detail-big tabular">
                  {formatPerkMoney(activePerk.cycle_used)}{' '}
                  <span>/ {formatPerkMoney(activePerk.cycle_total || activePerk.annual_potential)}</span>
                </div>
              </div>
              {(() => {
                const activeSeg = activePerk.cycle_periods?.find(
                  (s) => s.period_key === (usagePeriodKey || activePerk.period_key)
                );
                const segLabel =
                  activeSeg?.period_label || usagePeriodLabel || activePerk.period_label;
                const segUsed = activeSeg ? activeSeg.used_amount : activePerk.used_amount;
                const segAllow = activeSeg ? activeSeg.allowance : activePerk.allowance;
                const segHeading =
                  activeSeg?.is_current ||
                  (dateMode === 'ytd' && segLabel === activePerk.period_label)
                    ? `Current (${segLabel})`
                    : `Period (${segLabel})`;
                return (
                  <div style={{ textAlign: 'right' }}>
                    <div className="card-meta">{segHeading}</div>
                    <div className="perk-detail-ytd tabular">
                      {formatPerkMoney(segUsed)}{' '}
                      <span style={{ fontWeight: 500, color: 'var(--ink-muted)', fontSize: 13 }}>
                        / {formatPerkMoney(segAllow)}
                      </span>
                    </div>
                  </div>
                );
              })()}
            </div>

            {(activePerk.cycle_periods?.length ?? 0) > 1 && (
              <div className="perk-detail-history">
                <div className="perk-detail-history-hdr">
                  <span>Cycle History ({activePerk.cycle_label})</span>
                  <span className="card-meta">Tap any period to edit</span>
                </div>
                {renderCycleSegments(activePerk, {
                  selectedKey: usagePeriodKey || activePerk.period_key,
                  onSelect: handleSelectDetailPeriod,
                })}
              </div>
            )}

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
                    Amount Used in {usagePeriodLabel || activePerk.period_label} (max{' '}
                    {formatPerkMoney(usagePeriodAllowance || activePerk.allowance)})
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
                  {activePerk.usage_source === 'manual' ||
                  (usagePeriodKey && usagePeriodKey !== activePerk.period_key) ? (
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
