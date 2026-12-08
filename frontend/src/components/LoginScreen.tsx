import { AlertTriangle, Eye, EyeOff, Lock, ShieldCheck } from 'lucide-react';
import { type FormEvent, useState } from 'react';
import { api } from '../api/client';
import type { AuthStatus } from '../types/finance';

interface LoginScreenProps {
  authStatus: AuthStatus;
  notice?: string | null;
  onAuthenticated: (status: AuthStatus) => void;
}

export function LoginScreen({ authStatus, notice, onAuthenticated }: LoginScreenProps) {
  const [username, setUsername] = useState(authStatus.username_required ? '' : 'owner');
  const [password, setPassword] = useState('');
  const [showPassword, setShowPassword] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const handleSubmit = async (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    if (!password) {
      setError('Please enter your password.');
      return;
    }
    setSubmitting(true);
    setError(null);
    try {
      const next = await api.login(username.trim(), password);
      setPassword('');
      onAuthenticated(next);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Sign-in failed.');
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="auth-shell">
      <div className="auth-card">
        <div className="auth-brand">
          <img src="/icons/app-icon.jpg" alt="" className="auth-brand-icon" />
          <div>
            <h1 className="auth-title">SpendLedger</h1>
            <p className="auth-subtitle">Private personal spending ledger</p>
          </div>
        </div>

        {authStatus.misconfigured ? (
          <div className="auth-error" role="alert">
            <AlertTriangle size={18} style={{ flexShrink: 0, marginTop: 2 }} />
            <div>
              <strong>Server password not configured</strong>
              <p style={{ margin: '4px 0 0' }}>{authStatus.message}</p>
            </div>
          </div>
        ) : (
          <form className="auth-form" method="post" onSubmit={handleSubmit}>
            {notice && !error && (
              <div className="auth-notice" role="status">
                {notice}
              </div>
            )}

            {error && (
              <div className="auth-error" role="alert">
                <AlertTriangle size={16} style={{ flexShrink: 0, marginTop: 2 }} />
                <span>{error}</span>
              </div>
            )}

            <div className="auth-field">
              <label htmlFor="auth-username" className="auth-label">
                {authStatus.username_required ? 'Username' : 'Account (for Keychain / Face ID)'}
              </label>
              <input
                id="auth-username"
                name="username"
                type="text"
                className="input"
                autoComplete="username"
                autoCapitalize="none"
                autoCorrect="off"
                spellCheck={false}
                value={username}
                onChange={(e) => setUsername(e.target.value)}
                placeholder={authStatus.username_required ? 'Enter your username' : 'owner'}
                required={authStatus.username_required}
              />
            </div>

            <div className="auth-field">
              <label htmlFor="auth-password" className="auth-label">
                Password
              </label>
              <div className="auth-password-wrap">
                <input
                  id="auth-password"
                  name="password"
                  type={showPassword ? 'text' : 'password'}
                  className="input auth-password-input"
                  autoComplete="current-password"
                  autoFocus
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                  placeholder="Enter your password"
                  required
                />
                <button
                  type="button"
                  className="auth-toggle-btn"
                  aria-label={showPassword ? 'Hide password' : 'Show password'}
                  onClick={() => setShowPassword((v) => !v)}
                >
                  {showPassword ? <EyeOff size={16} /> : <Eye size={16} />}
                </button>
              </div>
            </div>

            <button
              id="auth-submit-btn"
              type="submit"
              className="btn btn-primary auth-submit"
              disabled={submitting}
            >
              <Lock size={15} />
              {submitting ? 'Unlocking…' : 'Unlock SpendLedger'}
            </button>

            <p className="auth-tip">
              <ShieldCheck size={14} style={{ flexShrink: 0 }} />
              <span>
                Save in iCloud Keychain to unlock with Face ID on iPhone. Sessions stay signed in
                for 30 days.
              </span>
            </p>
          </form>
        )}
      </div>
    </div>
  );
}
