import { useCallback, useEffect, useRef, useState } from 'react';
import { api, UNAUTHORIZED_EVENT } from './api/client';
import { BrandLogo } from './components/BrandLogo';
import { LinkBankModal } from './components/LinkBankModal';
import { LoginScreen } from './components/LoginScreen';
import { NavShell, type NavTab } from './components/NavShell';
import { useTheme } from './hooks/useTheme';
import { AccountsPage } from './pages/AccountsPage';
import { AdminUsersPage } from './pages/AdminUsersPage';
import { CategoriesPage } from './pages/CategoriesPage';
import { ExpensesPage } from './pages/ExpensesPage';
import { OverviewPage } from './pages/OverviewPage';
import { PerksPage } from './pages/PerksPage';
import { RecurringPage } from './pages/RecurringPage';
import { ReviewPage } from './pages/ReviewPage';
import type {
  AccountType,
  AppConfigStatus,
  AuthStatus,
  Category,
  Institution,
  LinkBankResponse,
  PeriodKey,
  RecoverSwipeResponse,
  ReviewPreferences,
  SummaryResponse,
  SwipeResponse,
  SyncResult,
} from './types/finance';
import {
  DEFAULT_REVIEW_PREFERENCES,
  resolveSwipeDateWindow,
} from './utils/swipeDates';

const AUTO_SYNC_STALE_MS = 5 * 60 * 1000;

export default function App() {
  const { theme, toggleTheme } = useTheme();
  const [authStatus, setAuthStatus] = useState<AuthStatus | null>(null);
  const [authLoading, setAuthLoading] = useState(true);
  const [authNotice, setAuthNotice] = useState<string | null>(null);

  const [activeTab, setActiveTab] = useState<NavTab>('overview');
  const [period, setPeriod] = useState<PeriodKey>('this_month');
  const [accountScope, setAccountScope] = useState<AccountType | 'all'>('all');

  const [configStatus, setConfigStatus] = useState<AppConfigStatus | null>(null);
  const [institutions, setInstitutions] = useState<Institution[]>([]);
  const [categories, setCategories] = useState<Category[]>([]);
  const [summary, setSummary] = useState<SummaryResponse | null>(null);
  const [reviewPrefs, setReviewPrefs] = useState<ReviewPreferences>(DEFAULT_REVIEW_PREFERENCES);
  const [unverifiedCount, setUnverifiedCount] = useState(0);
  const [priceIncreaseCount, setPriceIncreaseCount] = useState(0);
  const [expiringPerksCount, setExpiringPerksCount] = useState(0);
  const [loadingSummary, setLoadingSummary] = useState(true);
  const [syncing, setSyncing] = useState(false);

  const [linkModalOpen, setLinkModalOpen] = useState(false);
  const [repairInstitution, setRepairInstitution] = useState<Institution | null>(null);
  const [drillCategoryId, setDrillCategoryId] = useState('');
  const [drillAccountId, setDrillAccountId] = useState('');
  const [drillSearch, setDrillSearch] = useState('');
  const [drillViewType, setDrillViewType] = useState<'expenses' | 'income' | 'all'>('expenses');
  const [drillIncomeSource, setDrillIncomeSource] = useState('');
  const [refreshKey, setRefreshKey] = useState(0);
  const [toast, setToast] = useState<string | null>(null);

  const isUnlocked = Boolean(authStatus && authStatus.authenticated && !authStatus.misconfigured);

  const clearPrivateState = useCallback(() => {
    setActiveTab('overview');
    setConfigStatus(null);
    setInstitutions([]);
    setCategories([]);
    setSummary(null);
    setReviewPrefs(DEFAULT_REVIEW_PREFERENCES);
    setUnverifiedCount(0);
    setPriceIncreaseCount(0);
    setExpiringPerksCount(0);
    setLinkModalOpen(false);
    setRepairInstitution(null);
    setDrillCategoryId('');
    setDrillAccountId('');
    setDrillSearch('');
    setDrillViewType('expenses');
    setDrillIncomeSource('');
  }, []);

  const showToast = useCallback((message: string) => {
    setToast(message);
  }, []);

  useEffect(() => {
    let active = true;
    api
      .getAuthStatus()
      .then((status) => {
        if (active) setAuthStatus(status);
      })
      .catch(() => {
        if (active) {
          setAuthStatus({
            auth_enabled: true,
            authenticated: false,
            auth_mode: 'email_otp',
            username_required: false,
            misconfigured: false,
            message: '',
            username: '',
            user: null,
          });
        }
      })
      .finally(() => {
        if (active) setAuthLoading(false);
      });
    return () => {
      active = false;
    };
  }, []);

  useEffect(() => {
    const handleUnauthorized = () => {
      clearPrivateState();
      setAuthNotice('Your session expired. Please sign in again.');
      setAuthStatus((prev) => ({
        auth_enabled: true,
        authenticated: false,
        auth_mode: prev?.auth_mode ?? 'email_otp',
        username_required: prev?.username_required ?? false,
        misconfigured: false,
        message: '',
        username: '',
        user: null,
        console_otp_active: prev?.console_otp_active,
      }));
    };
    window.addEventListener(UNAUTHORIZED_EVENT, handleUnauthorized);
    return () => window.removeEventListener(UNAUTHORIZED_EVENT, handleUnauthorized);
  }, [clearPrivateState]);

  useEffect(() => {
    if (!toast) return;
    const timer = window.setTimeout(() => setToast(null), 3800);
    return () => window.clearTimeout(timer);
  }, [toast]);

  const loadCoreData = useCallback(async () => {
    const [cfg, insts, cats, prefs, recurringMeta, perksMeta] = await Promise.all([
      api.getConfigStatus(),
      api.getAccounts(),
      api.getCategories(),
      api.getReviewPreferences().catch(() => DEFAULT_REVIEW_PREFERENCES),
      api.getRecurring().catch(() => null),
      api.getPerks().catch(() => null),
    ]);
    const { startDate, endDate } = resolveSwipeDateWindow(prefs);
    const reviewMeta = await api.getReviewQueue({
      max_confidence: 99,
      limit: 1,
      start_date: startDate || undefined,
      end_date: endDate || undefined,
      hide_pending: prefs.swipe_hide_pending,
    });
    setConfigStatus(cfg);
    setInstitutions(insts);
    setCategories(cats);
    setReviewPrefs(prefs);
    setUnverifiedCount(reviewMeta.badge_unverified);
    if (recurringMeta) {
      setPriceIncreaseCount(recurringMeta.price_increase_count);
    }
    if (perksMeta) {
      setExpiringPerksCount(perksMeta.expiring_soon_count);
    }
  }, []);

  const loadSummary = useCallback(async () => {
    setLoadingSummary(true);
    try {
      const data = await api.getSummary(
        period,
        accountScope === 'all' ? undefined : accountScope
      );
      setSummary(data);
    } finally {
      setLoadingSummary(false);
    }
  }, [period, accountScope]);

  useEffect(() => {
    if (!isUnlocked) return;
    loadCoreData().catch(() => {
      // 401 is handled globally via UNAUTHORIZED_EVENT
    });
  }, [isUnlocked, loadCoreData, refreshKey]);

  useEffect(() => {
    if (!isUnlocked) return;
    loadSummary().catch(() => {
      // 401 is handled globally via UNAUTHORIZED_EVENT
    });
  }, [isUnlocked, loadSummary, refreshKey]);

  const syncingRef = useRef(false);
  const autoSyncAttemptRef = useRef(0);

  const bumpRefresh = useCallback(() => setRefreshKey((k) => k + 1), []);

  const handleSignOut = async () => {
    try {
      const next = await api.logout();
      clearPrivateState();
      setAuthNotice('Signed out cleanly.');
      setAuthStatus(next);
    } catch {
      clearPrivateState();
      setAuthNotice('Signed out.');
      setAuthStatus((prev) =>
        prev ? { ...prev, authenticated: false, username: '', user: null } : prev
      );
    }
  };

  const openNewLinkModal = () => {
    setRepairInstitution(null);
    setLinkModalOpen(true);
  };

  const openRepairModal = (inst: Institution) => {
    setRepairInstitution(inst);
    setLinkModalOpen(true);
  };

  const handleLinked = (res: LinkBankResponse) => {
    bumpRefresh();
    if (res.institution.provider_type === 'plaid' && res.sync.added === 0) {
      showToast(
        `Linked ${res.institution.name} via Plaid — tap Sync in a few seconds as history finishes loading.`
      );
      return;
    }
    const label = res.institution.provider_type === 'plaid' ? 'via Plaid' : '(fake data)';
    showToast(
      `Linked ${res.institution.name} ${label} — imported ${res.sync.added} transactions.`
    );
  };

  const handleReconnected = (name: string) => {
    bumpRefresh();
    showToast(`Reconnected ${name} cleanly.`);
  };

  const runSyncAll = useCallback(
    async (silent = false) => {
      if (syncingRef.current) return;
      syncingRef.current = true;
      setSyncing(true);
      try {
        const results = await api.syncAll();
        const added = results.reduce((s, r) => s + r.added, 0);
        const modified = results.reduce((s, r) => s + r.modified, 0);
        const removed = results.reduce((s, r) => s + r.removed, 0);

        if (added > 0 || modified > 0 || removed > 0) {
          bumpRefresh();
          if (added > 0 && modified === 0) {
            showToast(`Loaded ${added} new ${added === 1 ? 'transaction' : 'transactions'}.`);
          } else if (added > 0 || modified > 0) {
            showToast(`Synced: ${added} new, ${modified} updated.`);
          } else if (!silent) {
            showToast('Synced updates across accounts.');
          }
        } else if (!silent) {
          bumpRefresh();
          showToast('All accounts are already up to date.');
        } else {
          loadCoreData().catch(() => {});
        }
      } catch (err) {
        if (!silent) {
          bumpRefresh();
          showToast(err instanceof Error ? err.message : 'Sync failed.');
        } else {
          loadCoreData().catch(() => {});
        }
      } finally {
        syncingRef.current = false;
        setSyncing(false);
      }
    },
    [bumpRefresh, loadCoreData, showToast]
  );

  const handleSyncAll = useCallback(() => {
    autoSyncAttemptRef.current = Date.now();
    void runSyncAll(false);
  }, [runSyncAll]);

  const maybeAutoSync = useCallback(() => {
    if (!isUnlocked || syncingRef.current) return;
    const now = Date.now();
    if (now - autoSyncAttemptRef.current < AUTO_SYNC_STALE_MS) return;

    const hasStalePlaid = institutions.some((inst) => {
      if (inst.provider_type !== 'plaid' || inst.status !== 'connected') return false;
      if (!inst.last_synced_at) return true;
      const parsed = Date.parse(inst.last_synced_at);
      return Number.isNaN(parsed) || now - parsed >= AUTO_SYNC_STALE_MS;
    });

    if (hasStalePlaid) {
      autoSyncAttemptRef.current = now;
      void runSyncAll(true);
    }
  }, [isUnlocked, institutions, runSyncAll]);

  useEffect(() => {
    if (!isUnlocked) return;
    if (
      activeTab === 'expenses' ||
      activeTab === 'overview' ||
      activeTab === 'review' ||
      activeTab === 'recurring'
    ) {
      maybeAutoSync();
    }
  }, [isUnlocked, activeTab, maybeAutoSync]);

  useEffect(() => {
    if (!isUnlocked) return;
    const handleVisibility = () => {
      if (document.visibilityState === 'visible') {
        maybeAutoSync();
      }
    };
    document.addEventListener('visibilitychange', handleVisibility);
    return () => document.removeEventListener('visibilitychange', handleVisibility);
  }, [isUnlocked, maybeAutoSync]);

  const handleSingleSynced = (res: SyncResult) => {
    bumpRefresh();
    showToast(
      res.added > 0 || res.modified > 0
        ? `${res.institution_name}: ${res.added} new, ${res.modified} updated.`
        : `${res.institution_name} is already up to date.`
    );
  };

  const handleUnlinked = (name: string) => {
    bumpRefresh();
    showToast(`Unlinked ${name}.`);
  };

  const handleUpdateReviewPrefs = useCallback(
    (next: ReviewPreferences) => {
      setReviewPrefs(next);
      api
        .updateReviewPreferences(next)
        .then((saved) => setReviewPrefs(saved))
        .catch((err) => {
          showToast(err instanceof Error ? err.message : 'Failed to save swipe preferences.');
        });
    },
    [showToast]
  );

  const handleSwiped = useCallback(
    (res: SwipeResponse) => {
      setUnverifiedCount(res.badge_unverified);
      if (res.direction !== 'down') {
        void loadSummary();
        api
          .getCategories()
          .then(setCategories)
          .catch(() => {});
      }

      const bulkSuffix =
        res.merchant_updated_count > 1
          ? ` for all ${res.merchant_updated_count} "${res.transaction.merchant_name}" expenses`
          : !res.applied_to_same_merchant
            ? ' (this expense only)'
            : '';

      if (res.direction === 'income') {
        showToast(
          `Marked "${res.transaction.merchant_name}" as Income (${res.assigned_category.name})`
        );
      } else if (res.direction === 'right') {
        showToast(`Confirmed "${res.assigned_category.name}"${bulkSuffix} (100% reliable)`);
      } else if (res.direction === 'left') {
        showToast(`Updated${bulkSuffix} to "${res.assigned_category.name}" (100% reliable)`);
      } else {
        const nextAlt = res.updated_card?.next_plausible_category?.name;
        const pairLabel = nextAlt
          ? `"${res.assigned_category.name}" or "${nextAlt}"`
          : `"${res.assigned_category.name}"`;
        showToast(
          res.cycle_reset
            ? `Cycled all categories — showing ${pairLabel}`
            : `New options: ${pairLabel}`
        );
      }
    },
    [loadSummary, showToast]
  );

  const handleRecovered = useCallback(
    (res: RecoverSwipeResponse) => {
      setUnverifiedCount(res.badge_unverified);
      if (res.previous_direction !== 'down') {
        void loadSummary();
        api
          .getCategories()
          .then(setCategories)
          .catch(() => {});
      }

      const merchant = res.recovered_card?.transaction.merchant_name ?? 'last swipe';
      if (!res.matches_active_filter) {
        showToast(`Recovered "${merchant}" (outside current Swipe filter)`);
      } else if (res.previous_direction === 'income') {
        showToast(`Undid Income mark on "${merchant}" — ready to re-swipe`);
      } else if (res.restored_count > 1) {
        showToast(`Recovered all ${res.restored_count} "${merchant}" expenses — ready to re-swipe`);
      } else {
        showToast(`Recovered "${merchant}" — ready to re-swipe`);
      }
    },
    [loadSummary, showToast]
  );

  const drillToCategory = (categoryId: string) => {
    setDrillAccountId('');
    setDrillSearch('');
    setDrillIncomeSource('');
    setDrillViewType('expenses');
    setDrillCategoryId(categoryId);
    setActiveTab('expenses');
  };

  const drillToAccount = (accountId: string) => {
    setDrillCategoryId('');
    setDrillSearch('');
    setDrillIncomeSource('');
    setDrillViewType('expenses');
    setDrillAccountId(accountId);
    setActiveTab('expenses');
  };

  const drillToMerchant = (merchantName: string) => {
    setDrillCategoryId('');
    setDrillAccountId('');
    setDrillIncomeSource('');
    setDrillViewType('expenses');
    setDrillSearch(merchantName);
    setActiveTab('expenses');
  };

  const drillToIncome = (incomeSource = '') => {
    setDrillCategoryId('');
    setDrillAccountId('');
    setDrillSearch('');
    setDrillViewType('income');
    setDrillIncomeSource(incomeSource);
    setActiveTab('expenses');
  };

  if (authLoading || !authStatus) {
    return (
      <div className="auth-shell">
        <div className="auth-loading">
          <BrandLogo size={42} />
          <span className="muted">Checking session…</span>
        </div>
      </div>
    );
  }

  if (!isUnlocked) {
    return (
      <LoginScreen
        authStatus={authStatus}
        notice={authNotice}
        theme={theme}
        onToggleTheme={toggleTheme}
        onAuthenticated={(next) => {
          setAuthNotice(null);
          setAuthStatus(next);
          bumpRefresh();
        }}
      />
    );
  }

  const linkedAccountCount = institutions.reduce((sum, i) => sum + i.accounts.length, 0);

  return (
    <>
      <NavShell
        activeTab={activeTab}
        onChangeTab={(tab) => {
          if (tab !== 'expenses') {
            setDrillCategoryId('');
            setDrillAccountId('');
            setDrillSearch('');
            setDrillIncomeSource('');
            setDrillViewType('expenses');
          }
          setActiveTab(tab);
        }}
        configStatus={configStatus}
        linkedCount={linkedAccountCount}
        unverifiedCount={unverifiedCount}
        priceIncreaseCount={priceIncreaseCount}
        expiringPerksCount={expiringPerksCount}
        syncing={syncing}
        authEnabled={authStatus.auth_enabled}
        currentUser={authStatus.user}
        theme={theme}
        onToggleTheme={toggleTheme}
        onSyncAll={handleSyncAll}
        onOpenLinkModal={openNewLinkModal}
        onSignOut={handleSignOut}
      >
        {activeTab === 'overview' && (
          <OverviewPage
            summary={summary}
            loading={loadingSummary}
            period={period}
            accountScope={accountScope}
            onChangePeriod={setPeriod}
            onChangeScope={setAccountScope}
            onDrillToCategory={drillToCategory}
            onDrillToAccount={drillToAccount}
            onDrillToIncome={drillToIncome}
            onOpenLinkModal={openNewLinkModal}
          />
        )}

        {activeTab === 'review' && (
          <ReviewPage
            institutions={institutions}
            refreshKey={refreshKey}
            preferences={reviewPrefs}
            onUpdatePreferences={handleUpdateReviewPrefs}
            onBadgeCountChange={setUnverifiedCount}
            onSwiped={handleSwiped}
            onRecovered={handleRecovered}
            onToast={showToast}
            onOpenLinkModal={openNewLinkModal}
          />
        )}

        {activeTab === 'expenses' && (
          <ExpensesPage
            institutions={institutions}
            categories={categories}
            initialCategoryId={drillCategoryId}
            initialAccountId={drillAccountId}
            initialSearch={drillSearch}
            initialViewType={drillViewType}
            initialIncomeSource={drillIncomeSource}
            refreshKey={refreshKey}
            syncing={syncing}
            onClearExternalFilters={() => {
              setDrillCategoryId('');
              setDrillAccountId('');
              setDrillSearch('');
              setDrillIncomeSource('');
            }}
            onDataMutated={(updated, customToast) => {
              bumpRefresh();
              if (customToast) {
                showToast(customToast);
              } else if (updated && (updated.updated_same_merchant_count ?? 0) > 0) {
                const totalChanged = (updated.updated_same_merchant_count ?? 0) + 1;
                showToast(
                  `Updated all ${totalChanged} "${updated.merchant_name}" expenses to "${updated.category_name}".`
                );
              } else {
                showToast('Transaction updated.');
              }
            }}
            onOpenLinkModal={openNewLinkModal}
          />
        )}

        {activeTab === 'recurring' && (
          <RecurringPage
            institutions={institutions}
            refreshKey={refreshKey}
            onDataLoaded={(rec) => setPriceIncreaseCount(rec.price_increase_count)}
            onDrillToMerchant={drillToMerchant}
            onNotify={showToast}
            onOpenLinkModal={openNewLinkModal}
          />
        )}

        {activeTab === 'perks' && (
          <PerksPage
            institutions={institutions}
            refreshKey={refreshKey}
            onDataLoaded={(dash) => setExpiringPerksCount(dash.expiring_soon_count)}
            onNotify={showToast}
          />
        )}

        {activeTab === 'accounts' && (
          <AccountsPage
            institutions={institutions}
            configStatus={configStatus}
            categoryCount={categories.length}
            authEnabled={authStatus.auth_enabled}
            currentUser={authStatus.user}
            onOpenUsersAdmin={() => setActiveTab('users')}
            onOpenCategories={() => setActiveTab('categories')}
            onOpenLinkModal={openNewLinkModal}
            onRepairInstitution={openRepairModal}
            onSynced={handleSingleSynced}
            onSyncError={(msg) => {
              bumpRefresh();
              showToast(msg);
            }}
            onUnlinked={handleUnlinked}
            onSelectAccount={drillToAccount}
          />
        )}

        {activeTab === 'categories' && (
          <CategoriesPage
            categories={categories}
            onCategoriesChanged={(msg) => {
              bumpRefresh();
              showToast(msg);
            }}
            onSelectCategory={drillToCategory}
            onBack={() => setActiveTab('accounts')}
          />
        )}

        {activeTab === 'users' && authStatus.user?.role === 'admin' && (
          <AdminUsersPage
            currentUser={authStatus.user}
            onBack={() => setActiveTab('accounts')}
            onNotify={showToast}
          />
        )}
      </NavShell>

      <LinkBankModal
        isOpen={linkModalOpen}
        configStatus={configStatus}
        repairInstitution={repairInstitution}
        onClose={() => {
          setLinkModalOpen(false);
          setRepairInstitution(null);
        }}
        onLinked={handleLinked}
        onReconnected={handleReconnected}
      />

      {toast && (
        <div className="toast" role="status" aria-live="polite">
          {toast}
        </div>
      )}
    </>
  );
}
