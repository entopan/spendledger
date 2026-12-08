import { AlertTriangle, Eye, EyeOff, KeyRound, Lock, Moon, ShieldCheck, Sun } from 'lucide-react';
import { type FormEvent, useState } from 'react';
import { api } from '../api/client';
import type { ResolvedTheme } from '../hooks/useTheme';
import type { AuthStatus } from '../types/finance';
import { BrandLogo } from './BrandLogo';

interface LoginScreenProps {
  authStatus: AuthStatus;
  notice?: string | null;
  theme: ResolvedTheme;
  onToggleTheme: () => void;
  onAuthenticated: (status: AuthStatus) => void;
}

export function LoginScreen({
  authStatus,
  notice,
  theme,
  onToggleTheme,
  onAuthenticated,
}: LoginScreenProps) {
  const isTokenMode = authStatus.auth_mode !== 'password';

  const [token, setToken] = useState('');
  const [username, setUsername] = useState(authStatus.username_required ? '' : 'owner');
  const [password, setPassword] = useState('');
  const [showSecret, setShowSecret] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const handleSubmit = async (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    if (isTokenMode) {
      if (!token.trim()) {
        setError('Please enter your access token.');
        return;
      }
    } else if (!password) {
      setError('Please enter your password.');
      return;
    }

    setSubmitting(true);
    setError(null);
    try {
      const next = isTokenMode
        ? await api.loginWithToken(token.trim())
        : await api.login(username.trim(), password);
      setToken('');
      setPassword('');
      onAuthenticated(next);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Unlock failed.');
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="auth-shell">
      <div className="auth-card">
        <div className="auth-brand-row">
          <div className="auth-brand">
            <BrandLogo size={42} />
            <div>
              <h1 className="auth-title">SpendLedger</h1>
              <p className="auth-subtitle">Private personal spending ledger</p>
            </div>
          </div>
          <button
            type="button"
            className="icon-btn"
            aria-label={theme === 'dark' ? 'Switch to light mode' : 'Switch to dark mode'}
            onClick={onToggleTheme}
          >
            {theme === 'dark' ? <Sun size={15} /> : <Moon size={15} />}
          </button>
        </div>

        {authStatus.misconfigured ? (
          <div className="auth-error" role="alert">
            <AlertTriangle size={18} style={{ flexShrink: 0, marginTop: 2 }} />
            <div>
              <strong>Server access token not configured</strong>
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

            {isTokenMode ? (
              <div className="auth-field">
                <label htmlFor="auth-token" className="auth-label">
                  Access Token
                </label>
                <div className="auth-password-wrap">
                  <input
                    id="auth-token"
                    name="token"
                    type={showSecret ? 'text' : 'password'}
                    className="input auth-password-input"
                    autoComplete="current-password"
                    autoCapitalize="none"
                    autoCorrect="off"
                    spellCheck={false}
                    autoFocus
                    value={token}
                    onChange={(e) => setToken(e.target.value)}
                    placeholder="Paste your access token (sl_…)"
                    required
                  />
                  <button
                    type="button"
                    className="auth-toggle-btn"
                    aria-label={showSecret ? 'Hide access token' : 'Show access token'}
                    onClick={() => setShowSecret((v) => !v)}
                  >
                    {showSecret ? <EyeOff size={16} /> : <Eye size={16} />}
                  </button>
                </div>
              </div>
            ) : (
              <>
                <div className="auth-field">
                  <label htmlFor="auth-username" className="auth-label">
                    {authStatus.username_required
                      ? 'Username'
                      : 'Account (for Keychain / Face ID)'}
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
                      type={showSecret ? 'text' : 'password'}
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
                      aria-label={showSecret ? 'Hide password' : 'Show password'}
                      onClick={() => setShowSecret((v) => !v)}
                    >
                      {showSecret ? <EyeOff size={16} /> : <Eye size={16} />}
                    </button>
                  </div>
                </div>
              </>
            )}

            <button
              id="auth-submit-btn"
              type="submit"
              className="btn btn-primary auth-submit"
              disabled={submitting}
            >
              {isTokenMode ? <KeyRound size={15} /> : <Lock size={15} />}
              {submitting ? 'Unlocking…' : 'Unlock SpendLedger'}
            </button>

            <p className="auth-tip">
              <ShieldCheck size={14} style={{ flexShrink: 0 }} />
              <span>
                {isTokenMode
                  ? 'Enter your access token once — your device stays signed in for 30 days. Save in iCloud Keychain for Face ID autofill.'
                  : 'Save in iCloud Keychain to unlock with Face ID on iPhone. Sessions stay signed in for 30 days.'}
              </span>
            </p>
          </form>
        )}
      </div>
    </div>
  );
}
