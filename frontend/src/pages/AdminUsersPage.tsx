import {
  ArrowLeft,
  KeyRound,
  Shield,
  Trash2,
  UserCheck,
  UserPlus,
  UserX,
  Users,
} from 'lucide-react';
import { type FormEvent, useCallback, useEffect, useState } from 'react';
import { api } from '../api/client';
import type { AdminUser, AuthUser } from '../types/finance';

interface AdminUsersPageProps {
  currentUser: AuthUser;
  onBack: () => void;
  onNotify: (msg: string) => void;
}

function formatDateTime(iso: string | null): string {
  if (!iso) return 'Never signed in';
  const dt = new Date(iso);
  if (Number.isNaN(dt.getTime())) return iso;
  return dt.toLocaleDateString('en-US', {
    month: 'short',
    day: 'numeric',
    year: 'numeric',
  });
}

export function AdminUsersPage({ currentUser, onBack, onNotify }: AdminUsersPageProps) {
  const [users, setUsers] = useState<AdminUser[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const [newEmail, setNewEmail] = useState('');
  const [newName, setNewName] = useState('');
  const [newRole, setNewRole] = useState<'member' | 'admin'>('member');
  const [submitting, setSubmitting] = useState(false);
  const [busyUserId, setBusyUserId] = useState<string | null>(null);
  const [confirmDeleteId, setConfirmDeleteId] = useState<string | null>(null);

  const loadUsers = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const list = await api.getAdminUsers();
      setUsers(list);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Unable to load users.');
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    loadUsers();
  }, [loadUsers]);

  const handleRegister = async (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    const cleaned = newEmail.trim().toLowerCase();
    if (!cleaned || !cleaned.includes('@')) {
      setError('Please enter a valid email address.');
      return;
    }

    setSubmitting(true);
    setError(null);
    try {
      const created = await api.createAdminUser({
        email: cleaned,
        display_name: newName.trim(),
        role: newRole,
      });
      setNewEmail('');
      setNewName('');
      setNewRole('member');
      setUsers((prev) => [...prev, created]);
      onNotify(`Registered ${created.email} — they can now request a login code.`);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not register email.');
    } finally {
      setSubmitting(false);
    }
  };

  const handleToggleActive = async (user: AdminUser) => {
    setBusyUserId(user.id);
    setError(null);
    try {
      const updated = await api.updateAdminUser(user.id, { is_active: !user.is_active });
      setUsers((prev) => prev.map((u) => (u.id === user.id ? updated : u)));
      onNotify(
        updated.is_active
          ? `Re-enabled ${updated.email}.`
          : `Disabled ${updated.email} and signed them out.`
      );
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Update failed.');
    } finally {
      setBusyUserId(null);
    }
  };

  const handleRevokeSessions = async (user: AdminUser) => {
    setBusyUserId(user.id);
    setError(null);
    try {
      await api.updateAdminUser(user.id, { revoke_sessions: true });
      onNotify(`Signed ${user.email} out of all devices.`);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not revoke sessions.');
    } finally {
      setBusyUserId(null);
    }
  };

  const handleDelete = async (user: AdminUser) => {
    setBusyUserId(user.id);
    setError(null);
    try {
      await api.deleteAdminUser(user.id);
      setUsers((prev) => prev.filter((u) => u.id !== user.id));
      setConfirmDeleteId(null);
      onNotify(`Removed ${user.email} and their workspace data.`);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not delete user.');
    } finally {
      setBusyUserId(null);
    }
  };

  return (
    <section>
      <div className="page-header">
        <div>
          <button
            type="button"
            className="btn btn-ghost btn-sm mobile-only-back"
            onClick={onBack}
            style={{ marginBottom: 6, paddingLeft: 0 }}
          >
            <ArrowLeft size={14} />
            Back to Accounts
          </button>
          <h1 className="page-title">Registered Users</h1>
          <p className="page-subtitle">
            Only emails listed below can request a login code. Each user gets a 100% private
            workspace.
          </p>
        </div>
      </div>

      {/* Add User Form */}
      <div className="card" style={{ marginBottom: 16 }}>
        <div className="card-header" style={{ marginBottom: 12 }}>
          <h2 className="card-title">
            <UserPlus size={16} style={{ marginRight: 6, verticalAlign: '-2px' }} />
            Register New Email
          </h2>
        </div>

        {error && (
          <div className="auth-error" role="alert" style={{ marginBottom: 12 }}>
            <span>{error}</span>
          </div>
        )}

        <form className="admin-add-form" onSubmit={handleRegister}>
          <input
            id="admin-new-email"
            type="email"
            className="input"
            placeholder="person@example.com"
            autoCapitalize="none"
            autoCorrect="off"
            value={newEmail}
            onChange={(e) => setNewEmail(e.target.value)}
            required
          />
          <input
            id="admin-new-name"
            type="text"
            className="input"
            placeholder="Display name (optional)"
            value={newName}
            onChange={(e) => setNewName(e.target.value)}
          />
          <select
            id="admin-new-role"
            className="select"
            aria-label="User role"
            value={newRole}
            onChange={(e) => setNewRole(e.target.value as 'member' | 'admin')}
          >
            <option value="member">Member</option>
            <option value="admin">Admin</option>
          </select>
          <button
            id="admin-add-user-btn"
            type="submit"
            className="btn btn-primary"
            disabled={submitting}
          >
            <UserPlus size={15} />
            {submitting ? 'Adding…' : 'Register Email'}
          </button>
        </form>
      </div>

      {/* User List */}
      <div className="card">
        <div className="card-header">
          <h2 className="card-title">
            <Users size={16} style={{ marginRight: 6, verticalAlign: '-2px' }} />
            Allowed Accounts ({users.length})
          </h2>
        </div>

        {loading ? (
          <p className="muted" style={{ textAlign: 'center', padding: 24 }}>
            Loading registered users…
          </p>
        ) : (
          <div className="admin-users-list">
            {users.map((u) => {
              const isSelf = u.id === currentUser.id;
              const isBusy = busyUserId === u.id;
              return (
                <div key={u.id} id={`admin-user-${u.id}`} className="admin-user-row">
                  <div className="admin-user-main">
                    <div className="admin-user-title">
                      <strong>{u.display_name || u.email}</strong>
                      {u.role === 'admin' && (
                        <span className="pill pill-verified">
                          <Shield size={11} style={{ marginRight: 3 }} />
                          Admin
                        </span>
                      )}
                      {isSelf && <span className="pill pill-category">You</span>}
                      {!u.is_active && <span className="pill pill-pending">Disabled</span>}
                    </div>
                    <div className="admin-user-email">{u.email}</div>
                    <div className="admin-user-meta tabular">
                      <span>
                        {u.institution_count} {u.institution_count === 1 ? 'bank' : 'banks'}
                      </span>
                      <span>•</span>
                      <span>
                        {u.transaction_count}{' '}
                        {u.transaction_count === 1 ? 'expense' : 'expenses'}
                      </span>
                      <span>•</span>
                      <span>Last login: {formatDateTime(u.last_login_at)}</span>
                    </div>
                  </div>

                  {!isSelf && (
                    <div className="admin-user-actions">
                      <button
                        type="button"
                        className="btn btn-secondary btn-sm"
                        disabled={isBusy}
                        title="Sign this user out of all devices"
                        onClick={() => handleRevokeSessions(u)}
                      >
                        <KeyRound size={13} />
                        Revoke
                      </button>
                      <button
                        type="button"
                        className="btn btn-secondary btn-sm"
                        disabled={isBusy}
                        onClick={() => handleToggleActive(u)}
                      >
                        {u.is_active ? <UserX size={13} /> : <UserCheck size={13} />}
                        {u.is_active ? 'Disable' : 'Enable'}
                      </button>
                      {confirmDeleteId === u.id ? (
                        <button
                          type="button"
                          className="btn btn-danger btn-sm"
                          disabled={isBusy}
                          onClick={() => handleDelete(u)}
                        >
                          Confirm Remove
                        </button>
                      ) : (
                        <button
                          type="button"
                          className="btn btn-ghost btn-sm"
                          disabled={isBusy}
                          aria-label={`Remove ${u.email}`}
                          onClick={() => setConfirmDeleteId(u.id)}
                        >
                          <Trash2 size={13} />
                        </button>
                      )}
                    </div>
                  )}
                </div>
              );
            })}
          </div>
        )}
      </div>
    </section>
  );
}
