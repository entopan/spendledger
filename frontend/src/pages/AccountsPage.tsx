import { useState } from 'react';
import {
  AlertTriangle,
  Building2,
  ChevronRight,
  CreditCard,
  Landmark,
  Link2,
  Mail,
  Plus,
  RefreshCw,
  Shield,
  Trash2,
  Users,
} from 'lucide-react';
import { api, formatCurrency } from '../api/client';
import type { AppConfigStatus, AuthUser, Institution, SyncResult } from '../types/finance';

interface AccountsPageProps {
  institutions: Institution[];
  configStatus: AppConfigStatus | null;
  authEnabled?: boolean;
  currentUser?: AuthUser | null;
  onOpenUsersAdmin?: () => void;
  onOpenLinkModal: () => void;
  onRepairInstitution: (inst: Institution) => void;
  onSynced: (res: SyncResult) => void;
  onSyncError: (msg: string) => void;
  onUnlinked: (name: string) => void;
  onSelectAccount: (accountId: string) => void;
}

export function AccountsPage({
  institutions,
  configStatus,
  authEnabled = false,
  currentUser = null,
  onOpenUsersAdmin,
  onOpenLinkModal,
  onRepairInstitution,
  onSynced,
  onSyncError,
  onUnlinked,
  onSelectAccount,
}: AccountsPageProps) {
  const [busyInstId, setBusyInstId] = useState<string | null>(null);

  const creditAccounts = institutions.flatMap((i) =>
    i.accounts.filter((a) => a.type === 'credit')
  );
  const checkingAccounts = institutions.flatMap((i) =>
    i.accounts.filter((a) => a.type === 'depository')
  );

  const handleSync = async (instId: string) => {
    setBusyInstId(instId);
    try {
      const res = await api.syncInstitution(instId);
      onSynced(res);
    } catch (err) {
      onSyncError(err instanceof Error ? err.message : 'Sync failed.');
    } finally {
      setBusyInstId(null);
    }
  };

  const handleUnlink = async (inst: Institution) => {
    if (inst.provider_type === 'plaid' && configStatus?.plaid_env === 'production') {
      const confirmed = window.confirm(
        `Unlink ${inst.name}? On Plaid's free Trial Plan, removing an Item does NOT restore the 10-Item lifetime slot. If the bank just needs re-login, cancel and use "Reconnect" instead.`
      );
      if (!confirmed) return;
    }
    setBusyInstId(inst.id);
    try {
      await api.unlinkInstitution(inst.id);
      onUnlinked(inst.name);
    } finally {
      setBusyInstId(null);
    }
  };

  return (
    <section>
      <div className="page-header">
        <div>
          <h1 className="page-title">Bank Accounts</h1>
          <p className="page-subtitle">
            {configStatus?.plaid_configured
              ? currentUser?.role === 'admin'
                ? `Plaid ${configStatus.plaid_env === 'production' ? 'Production' : 'Sandbox'} connected • ${configStatus.linked_plaid_items} / ${configStatus.trial_item_limit} Trial slots used`
                : `Plaid ${configStatus.plaid_env === 'production' ? 'Production' : 'Sandbox'} connected`
              : 'Connect credit cards and checking accounts via Plaid or fake demo banks.'}
          </p>
        </div>

        <button
          id="accounts-link-bank-btn"
          type="button"
          className="btn btn-primary"
          onClick={onOpenLinkModal}
        >
          <Plus size={16} />
          Link Bank Account
        </button>
      </div>

      {authEnabled && currentUser && (
        <div className="account-identity-card">
          <div className="account-identity-info">
            <Mail size={15} style={{ flexShrink: 0, color: 'var(--ink-muted)' }} />
            <span className="account-identity-email">{currentUser.email}</span>
            {currentUser.role === 'admin' && (
              <span className="pill pill-verified">
                <Shield size={11} style={{ marginRight: 3 }} />
                Admin
              </span>
            )}
          </div>
          {currentUser.role === 'admin' && onOpenUsersAdmin && (
            <button
              id="accounts-manage-users-btn"
              type="button"
              className="btn btn-secondary btn-sm"
              onClick={onOpenUsersAdmin}
            >
              <Users size={14} />
              Manage Users
            </button>
          )}
        </div>
      )}

      {institutions.length === 0 ? (
        <div className="empty-state">
          <div className="empty-icon">
            <Building2 size={24} />
          </div>
          <h2 className="empty-title">Connect your first bank</h2>
          <p className="empty-desc">
            {configStatus?.plaid_configured
              ? 'No accounts are linked yet. Launch Plaid Hosted Link to connect a bank (or pick a fake demo bank to test offline).'
              : 'No bank accounts are linked right now. Choose from the built-in fake banks or configure Plaid credentials to link live accounts.'}
          </p>
          <button
            id="accounts-empty-link-btn"
            type="button"
            className="btn btn-primary"
            onClick={onOpenLinkModal}
          >
            <Plus size={16} />
            Link Bank Account
          </button>
        </div>
      ) : (
        <>
          {creditAccounts.length > 0 && (
            <div className="account-section">
              <h2 className="section-label">Credit Cards ({creditAccounts.length})</h2>
              <div className="accounts-grid">
                {creditAccounts.map((acc) => (
                  <div key={acc.id} className="card account-card">
                    <div className="account-card-top">
                      <div>
                        <div className="account-name">{acc.name}</div>
                        <div className="account-sub">
                          {acc.institution_name} • •••• {acc.mask}
                        </div>
                      </div>
                      <CreditCard size={18} color="var(--credit-color)" />
                    </div>
                    <div
                      style={{
                        display: 'flex',
                        alignItems: 'flex-end',
                        justifyContent: 'space-between',
                        gap: 10,
                      }}
                    >
                      <div>
                        <div className="card-meta">Current Balance</div>
                        <div className="account-balance tabular">
                          {formatCurrency(acc.current_balance)}
                        </div>
                      </div>
                      <button
                        type="button"
                        className="btn btn-ghost btn-sm"
                        onClick={() => onSelectAccount(acc.id)}
                      >
                        View expenses
                        <ChevronRight size={14} />
                      </button>
                    </div>
                  </div>
                ))}
              </div>
            </div>
          )}

          {checkingAccounts.length > 0 && (
            <div className="account-section">
              <h2 className="section-label">Checking Accounts ({checkingAccounts.length})</h2>
              <div className="accounts-grid">
                {checkingAccounts.map((acc) => (
                  <div key={acc.id} className="card account-card">
                    <div className="account-card-top">
                      <div>
                        <div className="account-name">{acc.name}</div>
                        <div className="account-sub">
                          {acc.institution_name} • •••• {acc.mask}
                        </div>
                      </div>
                      <Landmark size={18} color="var(--checking-color)" />
                    </div>
                    <div
                      style={{
                        display: 'flex',
                        alignItems: 'flex-end',
                        justifyContent: 'space-between',
                        gap: 10,
                      }}
                    >
                      <div>
                        <div className="card-meta">Available Balance</div>
                        <div className="account-balance tabular">
                          {formatCurrency(acc.current_balance)}
                        </div>
                      </div>
                      <button
                        type="button"
                        className="btn btn-ghost btn-sm"
                        onClick={() => onSelectAccount(acc.id)}
                      >
                        View expenses
                        <ChevronRight size={14} />
                      </button>
                    </div>
                  </div>
                ))}
              </div>
            </div>
          )}

          <div className="account-section">
            <h2 className="section-label">Connected Institutions</h2>
            {institutions.map((inst) => {
              const needsReauth = inst.status === 'needs_reauth';
              return (
                <div key={inst.id} className="institution-strip">
                  <div>
                    <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                      <span style={{ fontWeight: 600, fontSize: 14.5 }}>{inst.name}</span>
                      <span className="pill pill-transfer">
                        {inst.provider_type === 'plaid' ? 'Plaid' : 'Fake'}
                      </span>
                      {needsReauth && (
                        <span className="pill pill-pending">
                          <AlertTriangle size={11} style={{ marginRight: 4 }} />
                          Needs Reconnect
                        </span>
                      )}
                    </div>
                    <div className="card-meta">
                      {needsReauth && inst.error_message
                        ? inst.error_message
                        : inst.last_synced_at
                          ? `Last synced ${new Date(inst.last_synced_at).toLocaleTimeString([], {
                              hour: '2-digit',
                              minute: '2-digit',
                            })}`
                          : 'Not synced yet'}
                    </div>
                  </div>
                  <div className="header-actions">
                    {inst.provider_type === 'plaid' && (
                      <button
                        id={`repair-inst-${inst.id}`}
                        type="button"
                        className={`btn btn-sm ${needsReauth ? 'btn-primary' : 'btn-secondary'}`}
                        disabled={busyInstId === inst.id}
                        onClick={() => onRepairInstitution(inst)}
                      >
                        <Link2 size={14} />
                        Reconnect
                      </button>
                    )}
                    <button
                      id={`sync-inst-${inst.id}`}
                      type="button"
                      className="btn btn-secondary btn-sm"
                      disabled={busyInstId === inst.id}
                      onClick={() => handleSync(inst.id)}
                    >
                      <RefreshCw
                        size={14}
                        className={busyInstId === inst.id ? 'spin' : ''}
                      />
                      Sync Now
                    </button>
                    <button
                      id={`unlink-inst-${inst.id}`}
                      type="button"
                      className="btn btn-danger-soft btn-sm"
                      disabled={busyInstId === inst.id}
                      onClick={() => handleUnlink(inst)}
                    >
                      <Trash2 size={14} />
                      Unlink
                    </button>
                  </div>
                </div>
              );
            })}
          </div>
        </>
      )}
    </section>
  );
}
