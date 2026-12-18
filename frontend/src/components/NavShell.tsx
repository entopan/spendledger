import {
  Building2,
  Gift,
  Layers,
  LayoutGrid,
  LogOut,
  Moon,
  Plus,
  ReceiptText,
  RefreshCw,
  Repeat,
  Sun,
  Tag,
  Users,
} from 'lucide-react';
import type { ReactNode } from 'react';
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

const MOBILE_NAV_ITEMS: { id: Exclude<NavTab, 'users' | 'categories'>; label: string; icon: typeof LayoutGrid }[] = [
  { id: 'overview', label: 'Overview', icon: LayoutGrid },
  { id: 'review', label: 'Swipe', icon: Layers },
  { id: 'expenses', label: 'Expenses', icon: ReceiptText },
  { id: 'recurring', label: 'Recurring', icon: Repeat },
  { id: 'perks', label: 'Perks', icon: Gift },
  { id: 'accounts', label: 'Accounts', icon: Building2 },
];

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
  const modeLabel = configStatus?.plaid_configured
    ? configStatus.plaid_env === 'production'
      ? 'Plaid Live'
      : 'Plaid Sandbox'
    : 'Demo Mode';

  const nextThemeLabel = theme === 'dark' ? 'Switch to light mode' : 'Switch to dark mode';
  const isAdmin = currentUser?.role === 'admin';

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
                onClick={() => onChangeTab(id)}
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
                onClick={() => onChangeTab('users')}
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

      {/* Mobile Bottom Tab Bar (6 clean tabs; Categories accessible via Accounts) */}
      <nav className="bottom-nav" aria-label="Mobile Navigation">
        {MOBILE_NAV_ITEMS.map(({ id, label, icon: Icon }) => {
          const isSelected =
            activeTab === id ||
            (id === 'accounts' && (activeTab === 'categories' || activeTab === 'users'));
          return (
            <button
              key={id}
              id={`nav-mobile-${id}`}
              type="button"
              className={`bottom-nav-btn ${isSelected ? 'active' : ''}`}
              onClick={() => onChangeTab(id)}
            >
              <span className="bottom-nav-icon-wrap">
                <Icon size={18} strokeWidth={isSelected ? 2.2 : 1.85} />
                {id === 'review' && unverifiedCount > 0 && (
                  <span className="bottom-nav-badge tabular" aria-hidden="true">
                    {unverifiedCount > 99 ? '99+' : unverifiedCount}
                  </span>
                )}
                {id === 'recurring' && priceIncreaseCount > 0 && (
                  <span className="bottom-nav-badge bottom-nav-badge-alert tabular" aria-hidden="true">
                    {priceIncreaseCount > 9 ? '9+' : priceIncreaseCount}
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
      </nav>
    </div>
  );
}
