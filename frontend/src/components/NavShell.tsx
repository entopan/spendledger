import {
  Building2,
  Layers,
  LayoutGrid,
  LogOut,
  Plus,
  ReceiptText,
  RefreshCw,
  Tag,
} from 'lucide-react';
import type { ReactNode } from 'react';
import type { AppConfigStatus } from '../types/finance';

export type NavTab = 'overview' | 'review' | 'expenses' | 'accounts' | 'categories';

interface NavShellProps {
  activeTab: NavTab;
  onChangeTab: (tab: NavTab) => void;
  configStatus: AppConfigStatus | null;
  linkedCount: number;
  unverifiedCount: number;
  syncing: boolean;
  authEnabled?: boolean;
  onSyncAll: () => void;
  onOpenLinkModal: () => void;
  onSignOut?: () => void;
  children: ReactNode;
}

const NAV_ITEMS: { id: NavTab; label: string; icon: typeof LayoutGrid }[] = [
  { id: 'overview', label: 'Overview', icon: LayoutGrid },
  { id: 'review', label: 'Swipe', icon: Layers },
  { id: 'expenses', label: 'Expenses', icon: ReceiptText },
  { id: 'accounts', label: 'Accounts', icon: Building2 },
  { id: 'categories', label: 'Categories', icon: Tag },
];

export function NavShell({
  activeTab,
  onChangeTab,
  configStatus,
  linkedCount,
  unverifiedCount,
  syncing,
  authEnabled = false,
  onSyncAll,
  onOpenLinkModal,
  onSignOut,
  children,
}: NavShellProps) {
  const modeLabel = configStatus?.plaid_configured
    ? configStatus.plaid_env === 'production'
      ? 'Plaid Live'
      : 'Plaid Sandbox'
    : 'Fake Data Mode';

  return (
    <div className="app-shell">
      {/* Desktop Sidebar */}
      <aside className="sidebar" aria-label="Primary Navigation">
        <div>
          <div className="brand-mark">
            <img src="/icons/app-icon.jpg" alt="" className="brand-icon" />
            <div>
              <div className="brand-name">SpendLedger</div>
              <span className="demo-chip">{modeLabel}</span>
            </div>
          </div>

          <nav className="sidebar-nav">
            {NAV_ITEMS.map(({ id, label, icon: Icon }) => (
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
              </button>
            ))}
          </nav>
        </div>

        <div className="sidebar-footer">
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
          <img src="/icons/app-icon.jpg" alt="" className="brand-icon" />
          <span className="brand-name">SpendLedger</span>
        </div>
        <div className="header-actions">
          {linkedCount > 0 && (
            <button
              id="mobile-sync-btn"
              type="button"
              className="icon-btn"
              aria-label="Sync accounts"
              onClick={onSyncAll}
              disabled={syncing}
            >
              <RefreshCw size={16} className={syncing ? 'spin' : ''} />
            </button>
          )}
          <button
            id="mobile-link-bank-btn"
            type="button"
            className="btn btn-primary btn-sm"
            onClick={onOpenLinkModal}
          >
            <Plus size={15} />
            Link Bank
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
              <LogOut size={16} />
            </button>
          )}
        </div>
      </header>

      {/* Main Content */}
      <main className="main-content">{children}</main>

      {/* Mobile Bottom Tab Bar */}
      <nav className="bottom-nav" aria-label="Mobile Navigation">
        {NAV_ITEMS.map(({ id, label, icon: Icon }) => (
          <button
            key={id}
            id={`nav-mobile-${id}`}
            type="button"
            className={`bottom-nav-btn ${activeTab === id ? 'active' : ''}`}
            onClick={() => onChangeTab(id)}
          >
            <span className="bottom-nav-icon-wrap">
              <Icon size={19} strokeWidth={activeTab === id ? 2.2 : 1.8} />
              {id === 'review' && unverifiedCount > 0 && (
                <span className="bottom-nav-dot" aria-hidden="true" />
              )}
            </span>
            <span>{label}</span>
          </button>
        ))}
      </nav>
    </div>
  );
}
