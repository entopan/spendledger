import { useCallback, useEffect, useState } from 'react';
import { api, UNAUTHORIZED_EVENT } from './api/client';
import { BrandLogo } from './components/BrandLogo';
import { LinkBankModal } from './components/LinkBankModal';
import { LoginScreen } from './components/LoginScreen';
import { NavShell, type NavTab } from './components/NavShell';
import { useTheme } from './hooks/useTheme';
import { AccountsPage } from './pages/AccountsPage';
import { CategoriesPage } from './pages/CategoriesPage';
import { ExpensesPage } from './pages/ExpensesPage';
import { OverviewPage } from './pages/OverviewPage';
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
  SummaryResponse,
  SwipeResponse,
  SyncResult,
} from './types/finance';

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
  const [unverifiedCount, setUnverifiedCount] = useState(0);
  const [loadingSummary, setLoadingSummary] = useState(true);
  const [syncing, setSyncing] = useState(false);

  const [linkModalOpen, setLinkModalOpen] = useState(false);
  const [repairInstitution, setRepairInstitution] = useState<Institution | null>(null);
  const [drillCategoryId, setDrillCategoryId] = useState('');
  const [drillAccountId, setDrillAccountId] = useState('');
  const [refreshKey, setRefreshKey] = useState(0);
  const [toast, setToast] = useState<string | null>(null);

  const isUnlocked = Boolean(authStatus && authStatus.authenticated && !authStatus.misconfigured);

  const clearPrivateState = useCallback(() => {
    setConfigStatus(null);
    setInstitutions([]);
    setCategories([]);
    setSummary(null);
    setUnverifiedCount(0);
    setLinkModalOpen(false);
    setRepairInstitution(null);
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
            auth_mode: 'token',
            username_required: false,
            misconfigured: false,
            message: '',
            username: '',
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
      setAuthNotice('Your session expired. Please unlock again.');
      setAuthStatus((prev) => ({
        auth_enabled: true,
        authenticated: false,
        auth_mode: prev?.auth_mode ?? 'token',
        username_required: prev?.username_required ?? false,
        misconfigured: false,
        message: '',
        username: '',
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
    const [cfg, insts, cats, reviewMeta] = await Promise.all([
      api.getConfigStatus(),
      api.getAccounts(),
      api.getCategories(),
      api.getReviewQueue(99, 1),
    ]);
    setConfigStatus(cfg);
    setInstitutions(insts);
    setCategories(cats);
    setUnverifiedCount(reviewMeta.total_unverified);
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

  const bumpRefresh = () => setRefreshKey((k) => k + 1);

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
        prev ? { ...prev, authenticated: false, username: '' } : prev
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

  const handleSyncAll = async () => {
    setSyncing(true);
    try {
      const results = await api.syncAll();
      const added = results.reduce((s, r) => s + r.added, 0);
      const modified = results.reduce((s, r) => s + r.modified, 0);
      bumpRefresh();
      showToast(
        added > 0 || modified > 0
          ? `Synced: ${added} new, ${modified} updated.`
          : 'All accounts are already up to date.'
      );
    } catch (err) {
      bumpRefresh();
      showToast(err instanceof Error ? err.message : 'Sync failed.');
    } finally {
      setSyncing(false);
    }
  };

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

  const handleSwiped = (res: SwipeResponse) => {
    setUnverifiedCount(res.remaining_unverified);
    loadSummary();
    api.getCategories().then(setCategories);

    const bulkSuffix =
      res.merchant_updated_count > 1
        ? ` for all ${res.merchant_updated_count} "${res.transaction.merchant_name}" expenses`
        : '';

    if (res.direction === 'right') {
      showToast(`Confirmed "${res.assigned_category.name}"${bulkSuffix} (100% reliable)`);
    } else if (res.direction === 'left') {
      showToast(`Updated${bulkSuffix} to "${res.assigned_category.name}" (100% reliable)`);
    } else {
      showToast(
        res.cycle_reset
          ? `Cycled categories → trying "${res.assigned_category.name}" (${res.confidence}%) later`
          : `Ruled out both → trying "${res.assigned_category.name}" (${res.confidence}%) later`
      );
    }
  };

  const handleRecovered = (res: RecoverSwipeResponse) => {
    setUnverifiedCount(res.remaining_unverified);
    loadSummary();
    api.getCategories().then(setCategories);

    const merchant = res.recovered_card?.transaction.merchant_name ?? 'last swipe';
    if (res.restored_count > 1) {
      showToast(`Recovered all ${res.restored_count} "${merchant}" expenses — ready to re-swipe`);
    } else {
      showToast(`Recovered "${merchant}" — ready to re-swipe`);
    }
  };

  const drillToCategory = (categoryId: string) => {
    setDrillAccountId('');
    setDrillCategoryId(categoryId);
    setActiveTab('expenses');
  };

  const drillToAccount = (accountId: string) => {
    setDrillCategoryId('');
    setDrillAccountId(accountId);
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
          }
          setActiveTab(tab);
        }}
        configStatus={configStatus}
        linkedCount={linkedAccountCount}
        unverifiedCount={unverifiedCount}
        syncing={syncing}
        authEnabled={authStatus.auth_enabled}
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
            onOpenLinkModal={openNewLinkModal}
          />
        )}

        {activeTab === 'review' && (
          <ReviewPage
            institutions={institutions}
            refreshKey={refreshKey}
            onSwiped={handleSwiped}
            onRecovered={handleRecovered}
            onOpenLinkModal={openNewLinkModal}
          />
        )}

        {activeTab === 'expenses' && (
          <ExpensesPage
            institutions={institutions}
            categories={categories}
            initialCategoryId={drillCategoryId}
            initialAccountId={drillAccountId}
            refreshKey={refreshKey}
            onClearExternalFilters={() => {
              setDrillCategoryId('');
              setDrillAccountId('');
            }}
            onDataMutated={() => {
              bumpRefresh();
              showToast('Expense updated (100% reliable).');
            }}
            onOpenLinkModal={openNewLinkModal}
          />
        )}

        {activeTab === 'accounts' && (
          <AccountsPage
            institutions={institutions}
            configStatus={configStatus}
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
