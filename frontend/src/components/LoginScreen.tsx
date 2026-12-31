import {
  AlertTriangle,
  ArrowLeft,
  Eye,
  EyeOff,
  KeyRound,
  Lock,
  Mail,
  Moon,
  ShieldCheck,
  Sun,
} from 'lucide-react';
import { type FormEvent, useEffect, useState } from 'react';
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
  const isOtpMode = authStatus.auth_mode === 'email_otp';
  const isTokenMode = authStatus.auth_mode === 'token';

  // Email OTP state
  const [step, setStep] = useState<'email' | 'code'>('email');
  const [email, setEmail] = useState('');
  const [code, setCode] = useState('');
  const [otpInfo, setOtpInfo] = useState<string | null>(null);
  const [cooldown, setCooldown] = useState(0);

  // Legacy token / password state
  const [token, setToken] = useState('');
  const [username, setUsername] = useState(authStatus.username_required ? '' : 'owner');
  const [password, setPassword] = useState('');
  const [showSecret, setShowSecret] = useState(false);

  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (cooldown <= 0) return;
    const timer = window.setInterval(() => {
      setCooldown((c) => (c <= 1 ? 0 : c - 1));
    }, 1000);
    return () => window.clearInterval(timer);
  }, [cooldown]);

  const handleRequestCode = async (e?: FormEvent<HTMLFormElement>) => {
    e?.preventDefault();
    const cleaned = email.trim().toLowerCase();
    if (!cleaned || !cleaned.includes('@')) {
      setError('Please enter your registered email address.');
      return;
    }

    setSubmitting(true);
    setError(null);
    try {
      const res = await api.requestLoginCode(cleaned);
      setEmail(cleaned);
      setCode('');
      setOtpInfo(res.message);
      setCooldown(res.cooldown_seconds || 60);
      setStep('code');
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Unable to send login code.');
    } finally {
      setSubmitting(false);
    }
  };

  const handleVerifyCode = async (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    const digits = code.replace(/\D/g, '');
    if (digits.length !== 6) {
      setError('Please enter the 6-digit login code from your email.');
      return;
    }

    setSubmitting(true);
    setError(null);
    try {
      const next = await api.verifyLoginCode(email.trim().toLowerCase(), digits);
      setCode('');
      onAuthenticated(next);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Invalid or expired login code.');
    } finally {
      setSubmitting(false);
    }
  };

  const handleLegacySubmit = async (e: FormEvent<HTMLFormElement>) => {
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
              <strong>
                {isOtpMode ? 'Email delivery not configured' : 'Server authentication not configured'}
              </strong>
              <p style={{ margin: '4px 0 0' }}>{authStatus.message}</p>
            </div>
          </div>
        ) : isOtpMode ? (
          step === 'email' ? (
            <form className="auth-form" method="post" onSubmit={handleRequestCode}>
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
                <label htmlFor="auth-email" className="auth-label">
                  Registered Email
                </label>
                <input
                  id="auth-email"
                  name="email"
                  type="email"
                  className="input"
                  autoComplete="email"
                  autoCapitalize="none"
                  autoCorrect="off"
                  spellCheck={false}
                  autoFocus
                  value={email}
                  onChange={(e) => setEmail(e.target.value)}
                  placeholder="you@example.com"
                  required
                />
              </div>

              <button
                id="auth-request-code-btn"
                type="submit"
                className="btn btn-primary auth-submit"
                disabled={submitting}
              >
                <Mail size={15} />
                {submitting ? 'Sending Code…' : 'Send Login Code'}
              </button>

              <p className="auth-tip">
                <ShieldCheck size={14} style={{ flexShrink: 0 }} />
                <span>
                  {(() => {
                    const ttl = authStatus.idle_timeout_seconds ?? 0;
                    if (ttl > 0) {
                      const label =
                        ttl >= 60 && ttl % 60 === 0
                          ? `${ttl / 60} ${ttl / 60 === 1 ? 'minute' : 'minutes'}`
                          : `${ttl} ${ttl === 1 ? 'second' : 'seconds'}`;
                      return `Registered emails only — we'll email you a one-time 6-digit passcode. Bound to this device and signs out after ${label} of inactivity.`;
                    }
                    return "Registered emails only — we'll email you a one-time 6-digit passcode. Your login is bound to this device and stays signed in until you close the app/browser or reboot.";
                  })()}
                </span>
              </p>
            </form>
          ) : (
            <form className="auth-form" method="post" onSubmit={handleVerifyCode}>
              <div className="auth-email-chip">
                <span className="auth-email-chip-text">{email}</span>
                <button
                  id="auth-change-email-btn"
                  type="button"
                  className="date-link-btn"
                  onClick={() => {
                    setStep('email');
                    setCode('');
                    setError(null);
                    setOtpInfo(null);
                  }}
                >
                  <ArrowLeft size={12} style={{ marginRight: 3, verticalAlign: '-1px' }} />
                  Change
                </button>
              </div>

              {otpInfo && !error && (
                <div className="auth-notice" role="status">
                  {otpInfo}
                </div>
              )}

              {authStatus.console_otp_active && (
                <div className="auth-dev-note">
                  Local dev mode: no SMTP configured — check the backend server log for your 6-digit
                  passcode.
                </div>
              )}

              {error && (
                <div className="auth-error" role="alert">
                  <AlertTriangle size={16} style={{ flexShrink: 0, marginTop: 2 }} />
                  <span>{error}</span>
                </div>
              )}

              <div className="auth-field">
                <label htmlFor="auth-otp-code" className="auth-label">
                  6-Digit Login Code
                </label>
                <input
                  id="auth-otp-code"
                  name="one-time-code"
                  type="text"
                  inputMode="numeric"
                  pattern="[0-9]*"
                  autoComplete="one-time-code"
                  maxLength={6}
                  autoFocus
                  className="input otp-input tabular"
                  value={code}
                  onChange={(e) => setCode(e.target.value.replace(/\D/g, '').slice(0, 6))}
                  placeholder="000000"
                  required
                />
              </div>

              <button
                id="auth-verify-code-btn"
                type="submit"
                className="btn btn-primary auth-submit"
                disabled={submitting || code.replace(/\D/g, '').length < 6}
              >
                <KeyRound size={15} />
                {submitting ? 'Verifying…' : 'Verify & Sign In'}
              </button>

              <div className="auth-resend-row">
                <span className="muted" style={{ fontSize: 12.5 }}>
                  Didn&apos;t receive a code?
                </span>
                <button
                  id="auth-resend-code-btn"
                  type="button"
                  className="date-link-btn"
                  disabled={submitting || cooldown > 0}
                  onClick={() => handleRequestCode()}
                >
                  {cooldown > 0 ? `Resend in ${cooldown}s` : 'Resend code'}
                </button>
              </div>
            </form>
          )
        ) : (
          <form className="auth-form" method="post" onSubmit={handleLegacySubmit}>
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
                {(() => {
                  const ttl = authStatus.idle_timeout_seconds ?? 0;
                  if (ttl > 0) {
                    const label =
                      ttl >= 60 && ttl % 60 === 0
                        ? `${ttl / 60} ${ttl / 60 === 1 ? 'minute' : 'minutes'}`
                        : `${ttl} ${ttl === 1 ? 'second' : 'seconds'}`;
                    return isTokenMode
                      ? `Save in iCloud Keychain for Face ID autofill. Bound to this device and signs out after ${label} of inactivity.`
                      : `Save in iCloud Keychain to unlock with Face ID on iPhone. Bound to this device and signs out after ${label} of inactivity.`;
                  }
                  return isTokenMode
                    ? 'Save in iCloud Keychain for Face ID autofill. Bound to this device — stays signed in until you close the app/browser or reboot.'
                    : 'Save in iCloud Keychain to unlock with Face ID on iPhone. Bound to this device — stays signed in until you close the app/browser or reboot.';
                })()}
              </span>
            </p>
          </form>
        )}
      </div>
    </div>
  );
}
