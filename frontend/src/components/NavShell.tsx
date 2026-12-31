import {
  Building2,
  Check,
  ChevronRight,
  Gift,
  Layers,
  LayoutGrid,
  LogOut,
  Moon,
  MoreHorizontal,
  Plus,
  ReceiptText,
  RefreshCw,
  Repeat,
  Sun,
  Tag,
  Users,
  X,
} from 'lucide-react';
import { useEffect, useState, type ReactNode } from 'react';
import type { ResolvedTheme } from '../hooks/useTheme';
import type { AppConfigStatus, AuthUser } from '../types/finance';
import { BrandLogo } from './BrandLogo';

export type NavTab =
  | 'overview'
  | 'review'
  | 'expenses'
  | 'recurring'
  | 'perks'
  | 'accounts'
  | 'categories'
  | 'users';

interface NavShellProps {
  activeTab: NavTab;
  onChangeTab: (tab: NavTab) => void;
  configStatus: AppConfigStatus | null;
  linkedCount: number;
  unverifiedCount: number;
  priceIncreaseCount?: number;
  expiringPerksCount?: number;
  syncing: boolean;
  authEnabled?: boolean;
  currentUser?: AuthUser | null;
  theme: ResolvedTheme;
  onToggleTheme: () => void;
  onSyncAll: () => void;
  onOpenLinkModal: () => void;
  onSignOut?: () => void;
  children: ReactNode;
}

const DESKTOP_NAV_ITEMS: { id: Exclude<NavTab, 'users'>; label: string; icon: typeof LayoutGrid }[] = [
  { id: 'overview', label: 'Overview', icon: LayoutGrid },
  { id: 'review', label: 'Swipe', icon: Layers },
  { id: 'expenses', label: 'Expenses', icon: ReceiptText },
  { id: 'recurring', label: 'Recurring', icon: Repeat },
  { id: 'perks', label: 'Perks', icon: Gift },
  { id: 'accounts', label: 'Accounts', icon: Building2 },
  { id: 'categories', label: 'Categories', icon: Tag },
];

const MOBILE_PRIMARY_ITEMS: { id: 'overview' | 'perks' | 'review'; label: string; icon: typeof LayoutGrid }[] = [
  { id: 'overview', label: 'Overview', icon: LayoutGrid },
  { id: 'perks', label: 'Perks', icon: Gift },
  { id: 'review', label: 'Swipe', icon: Layers },
];

const MOBILE_OVERFLOW_ITEMS: {
  id: 'expenses' | 'recurring' | 'accounts' | 'categories';
  label: string;
  hint: string;
  icon: typeof LayoutGrid;
}[] = [
  { id: 'expenses', label: 'Expenses', hint: 'Expenses, income & search', icon: ReceiptText },
  { id: 'recurring', label: 'Recurring', hint: 'Subscriptions & price alerts', icon: Repeat },
  { id: 'accounts', label: 'Accounts', hint: 'Linked institutions & sync', icon: Building2 },
  { id: 'categories', label: 'Categories', hint: 'Categories & merchant rules', icon: Tag },
];

const OVERFLOW_LABEL_BY_TAB: Partial<Record<NavTab, string>> = {
  expenses: 'Expenses',
  recurring: 'Recurring',
  accounts: 'Accounts',
  categories: 'Categories',
  users: 'Users',
};

export function NavShell({
  activeTab,
  onChangeTab,
  configStatus,
  linkedCount,
  unverifiedCount,
  priceIncreaseCount = 0,
  expiringPerksCount = 0,
  syncing,
  authEnabled = false,
  currentUser = null,
  theme,
  onToggleTheme,
  onSyncAll,
  onOpenLinkModal,
  onSignOut,
  children,
}: NavShellProps) {
  const [moreOpen, setMoreOpen] = useState(false);

  const modeLabel = configStatus?.plaid_configured
    ? configStatus.plaid_env === 'production'
      ? 'Plaid Live'
      : 'Plaid Sandbox'
    : 'Demo Mode';

  const nextThemeLabel = theme === 'dark' ? 'Switch to light mode' : 'Switch to dark mode';
  const isAdmin = currentUser?.role === 'admin';
  const isOverflowTabActive = activeTab in OVERFLOW_LABEL_BY_TAB;

  useEffect(() => {
    if (!moreOpen) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setMoreOpen(false);
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [moreOpen]);

  const handleSelectTab = (tab: NavTab) => {
    setMoreOpen(false);
    onChangeTab(tab);
  };

  return (
    <div className="app-shell">
      {/* Desktop Sidebar */}
      <aside className="sidebar" aria-label="Primary Navigation">
        <div>
          <div className="sidebar-brand-row">
            <div className="brand-mark">
              <BrandLogo size={34} />
              <div>
                <div className="brand-name">SpendLedger</div>
                <span className="demo-chip">{modeLabel}</span>
              </div>
            </div>
            <button
              id="desktop-theme-btn"
              type="button"
              className="icon-btn"
              aria-label={nextThemeLabel}
              title={nextThemeLabel}
              onClick={onToggleTheme}
            >
              {theme === 'dark' ? <Sun size={15} /> : <Moon size={15} />}
            </button>
          </div>

          <nav className="sidebar-nav">
            {DESKTOP_NAV_ITEMS.map(({ id, label, icon: Icon }) => (
              <button
                key={id}
                id={`nav-desktop-${id}`}
                type="button"
                className={`sidebar-btn ${activeTab === id ? 'active' : ''}`}
                onClick={() => handleSelectTab(id)}
              >
                <Icon size={18} strokeWidth={2} />
                <span style={{ flex: 1 }}>{label}</span>
                {id === 'review' && unverifiedCount > 0 && (
                  <span className="nav-badge tabular">
                    {unverifiedCount > 99 ? '99+' : unverifiedCount}
                  </span>
                )}
                {id === 'recurring' && priceIncreaseCount > 0 && (
                  <span
                    className="nav-badge nav-badge-alert tabular"
                    title={`${priceIncreaseCount} price increase${priceIncreaseCount === 1 ? '' : 's'} detected`}
                  >
                    {priceIncreaseCount}
                  </span>
                )}
                {id === 'perks' && expiringPerksCount > 0 && (
                  <span
                    className="nav-badge nav-badge-warn tabular"
                    title={`${expiringPerksCount} perk${expiringPerksCount === 1 ? '' : 's'} expiring soon`}
                  >
                    {expiringPerksCount > 99 ? '99+' : expiringPerksCount}
                  </span>
                )}
              </button>
            ))}

            {authEnabled && isAdmin && (
              <button
                id="nav-desktop-users"
                type="button"
                className={`sidebar-btn ${activeTab === 'users' ? 'active' : ''}`}
                onClick={() => handleSelectTab('users')}
              >
                <Users size={18} strokeWidth={2} />
                <span style={{ flex: 1 }}>Users</span>
              </button>
            )}
          </nav>
        </div>

        <div className="sidebar-footer">
          {authEnabled && currentUser?.email && (
            <div className="sidebar-user-chip" title={currentUser.email}>
              <span className="sidebar-user-email">{currentUser.email}</span>
              {isAdmin && <span className="pill pill-verified">Admin</span>}
            </div>
          )}
          <button
            id="sidebar-link-bank-btn"
            type="button"
            className="btn btn-primary"
            onClick={onOpenLinkModal}
          >
            <Plus size={16} />
            Link Bank Account
          </button>
          {linkedCount > 0 && (
            <button
              id="sidebar-sync-btn"
              type="button"
              className="btn btn-secondary"
              onClick={onSyncAll}
              disabled={syncing}
            >
              <RefreshCw size={15} className={syncing ? 'spin' : ''} />
              {syncing ? 'Syncing…' : 'Sync Accounts'}
            </button>
          )}
          {authEnabled && onSignOut && (
            <button
              id="sidebar-signout-btn"
              type="button"
              className="btn btn-ghost-signout"
              onClick={onSignOut}
            >
              <LogOut size={15} />
              Sign Out
            </button>
          )}
        </div>
      </aside>

      {/* Mobile Top Header */}
      <header className="mobile-header">
        <div className="brand-mark">
          <BrandLogo size={32} />
          <span className="brand-name">SpendLedger</span>
        </div>
        <div className="header-actions">
          <button
            id="mobile-theme-btn"
            type="button"
            className="icon-btn"
            aria-label={nextThemeLabel}
            title={nextThemeLabel}
            onClick={onToggleTheme}
          >
            {theme === 'dark' ? <Sun size={15} /> : <Moon size={15} />}
          </button>
          {linkedCount > 0 && (
            <button
              id="mobile-sync-btn"
              type="button"
              className="icon-btn"
              aria-label="Sync accounts"
              title="Sync accounts"
              onClick={onSyncAll}
              disabled={syncing}
            >
              <RefreshCw size={15} className={syncing ? 'spin' : ''} />
            </button>
          )}
          <button
            id="mobile-link-bank-btn"
            type="button"
            className="btn btn-primary btn-sm"
            onClick={onOpenLinkModal}
          >
            <Plus size={14} />
            Link
          </button>
          {authEnabled && onSignOut && (
            <button
              id="mobile-signout-btn"
              type="button"
              className="icon-btn"
              aria-label="Sign out"
              title="Sign out"
              onClick={onSignOut}
            >
              <LogOut size={15} />
            </button>
          )}
        </div>
      </header>

      {/* Main Content */}
      <main className="main-content">{children}</main>

      {/* Mobile "..." Overflow Sheet */}
      {moreOpen && (
        <>
          <div
            className="mobile-more-backdrop"
            aria-hidden="true"
            onClick={() => setMoreOpen(false)}
          />
          <div
            id="mobile-more-sheet"
            className="mobile-more-sheet"
            role="dialog"
            aria-label="More views"
          >
            <div className="mobile-more-header">
              <span className="mobile-more-title">More Views</span>
              <button
                type="button"
                className="mobile-more-close"
                aria-label="Close menu"
                onClick={() => setMoreOpen(false)}
              >
                <X size={15} />
              </button>
            </div>
            <div className="mobile-more-list">
              {MOBILE_OVERFLOW_ITEMS.map(({ id, label, hint, icon: Icon }) => {
                const isSelected = activeTab === id;
                return (
                  <button
                    key={id}
                    id={`nav-mobile-${id}`}
                    type="button"
                    className={`mobile-more-item ${isSelected ? 'active' : ''}`}
                    onClick={() => handleSelectTab(id)}
                  >
                    <span className={`mobile-more-icon ${isSelected ? 'active' : ''}`}>
                      <Icon size={17} strokeWidth={2} />
                    </span>
                    <span className="mobile-more-text">
                      <span className="mobile-more-label">{label}</span>
                      <span className="mobile-more-hint">{hint}</span>
                    </span>
                    {id === 'recurring' && priceIncreaseCount > 0 && (
                      <span className="nav-badge nav-badge-alert tabular">
                        {priceIncreaseCount} alert{priceIncreaseCount === 1 ? '' : 's'}
                      </span>
                    )}
                    <span className="mobile-more-chevron" aria-hidden="true">
                      {isSelected ? <Check size={16} /> : <ChevronRight size={16} />}
                    </span>
                  </button>
                );
              })}

              {authEnabled && isAdmin && (
                <button
                  id="nav-mobile-users"
                  type="button"
                  className={`mobile-more-item ${activeTab === 'users' ? 'active' : ''}`}
                  onClick={() => handleSelectTab('users')}
                >
                  <span className={`mobile-more-icon ${activeTab === 'users' ? 'active' : ''}`}>
                    <Users size={17} strokeWidth={2} />
                  </span>
                  <span className="mobile-more-text">
                    <span className="mobile-more-label">Users</span>
                    <span className="mobile-more-hint">Manage workspace access</span>
                  </span>
                  <span className="mobile-more-chevron" aria-hidden="true">
                    {activeTab === 'users' ? <Check size={16} /> : <ChevronRight size={16} />}
                  </span>
                </button>
              )}
            </div>
          </div>
        </>
      )}

      {/* Mobile Bottom Tab Bar: 3 Primary Tabs (Overview, Perks, Swipe) + "..." Overflow */}
      <nav className="bottom-nav" aria-label="Mobile Navigation">
        {MOBILE_PRIMARY_ITEMS.map(({ id, label, icon: Icon }) => {
          const isSelected = activeTab === id && !moreOpen;
          return (
            <button
              key={id}
              id={`nav-mobile-${id}`}
              type="button"
              className={`bottom-nav-btn ${isSelected ? 'active' : ''}`}
              onClick={() => handleSelectTab(id)}
            >
              <span className="bottom-nav-icon-wrap">
                <Icon size={19} strokeWidth={isSelected ? 2.25 : 1.85} />
                {id === 'review' && unverifiedCount > 0 && (
                  <span className="bottom-nav-badge tabular" aria-hidden="true">
                    {unverifiedCount > 99 ? '99+' : unverifiedCount}
                  </span>
                )}
                {id === 'perks' && expiringPerksCount > 0 && (
                  <span className="bottom-nav-badge bottom-nav-badge-warn tabular" aria-hidden="true">
                    {expiringPerksCount > 9 ? '9+' : expiringPerksCount}
                  </span>
                )}
              </span>
              <span className="bottom-nav-label">{label}</span>
            </button>
          );
        })}

        <button
          id="nav-mobile-more"
          type="button"
          className={`bottom-nav-btn ${moreOpen || isOverflowTabActive ? 'active' : ''}`}
          aria-expanded={moreOpen}
          aria-controls="mobile-more-sheet"
          aria-label="More navigation tabs"
          onClick={() => setMoreOpen((prev) => !prev)}
        >
          <span className="bottom-nav-icon-wrap">
            <MoreHorizontal size={19} strokeWidth={moreOpen || isOverflowTabActive ? 2.4 : 2} />
            {priceIncreaseCount > 0 && (
              <span
                className="bottom-nav-dot-alert"
                aria-label={`${priceIncreaseCount} price increase alerts`}
              />
            )}
          </span>
          <span className="bottom-nav-label">
            {isOverflowTabActive ? OVERFLOW_LABEL_BY_TAB[activeTab] : 'More'}
          </span>
        </button>
      </nav>
    </div>
  );
}
