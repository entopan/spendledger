import { useCallback, useEffect, useState } from 'react';
import {
  ArrowLeft,
  Check,
  CreditCard,
  ExternalLink,
  Landmark,
  RefreshCw,
  ShieldCheck,
  Sparkles,
  X,
} from 'lucide-react';
import { api, formatCurrency } from '../api/client';
import type {
  AppConfigStatus,
  AvailableInstitution,
  Institution,
  LinkBankResponse,
  PlaidLinkTokenResponse,
} from '../types/finance';

interface LinkBankModalProps {
  isOpen: boolean;
  configStatus: AppConfigStatus | null;
  repairInstitution: Institution | null;
  onClose: () => void;
  onLinked: (res: LinkBankResponse) => void;
  onReconnected: (name: string) => void;
}

export function LinkBankModal({
  isOpen,
  configStatus,
  repairInstitution,
  onClose,
  onLinked,
  onReconnected,
}: LinkBankModalProps) {
  const plaidAvailable = Boolean(configStatus?.plaid_configured);
  const [sourceTab, setSourceTab] = useState<'plaid' | 'mock'>(
    plaidAvailable ? 'plaid' : 'mock'
  );

  // Mock bank state
  const [institutions, setInstitutions] = useState<AvailableInstitution[]>([]);
  const [loadingMock, setLoadingMock] = useState(false);
  const [selectedInst, setSelectedInst] = useState<AvailableInstitution | null>(null);
  const [selectedAccIds, setSelectedAccIds] = useState<string[]>([]);

  // Plaid Hosted Link state
  const [plaidSession, setPlaidSession] = useState<PlaidLinkTokenResponse | null>(null);
  const [checkingPlaid, setCheckingPlaid] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!isOpen) return;
    setError(null);
    setSelectedInst(null);
    setSelectedAccIds([]);
    setPlaidSession(null);
    setSourceTab(repairInstitution ? 'plaid' : plaidAvailable ? 'plaid' : 'mock');

    if (!repairInstitution && plaidAvailable) {
      api
        .getPendingPlaidSession()
        .then((pending) => {
          if (pending && pending.mode === 'new') setPlaidSession(pending);
        })
        .catch(() => {});
    }
  }, [isOpen, plaidAvailable, repairInstitution]);

  useEffect(() => {
    if (!isOpen || repairInstitution || sourceTab !== 'mock') return;
    let cancelled = false;
    setLoadingMock(true);
    api
      .getProviderInstitutions()
      .then((data) => {
        if (!cancelled) setInstitutions(data);
      })
      .catch((err) => {
        if (!cancelled) {
          setError(err instanceof Error ? err.message : 'Failed to load demo banks.');
        }
      })
      .finally(() => {
        if (!cancelled) setLoadingMock(false);
      });
    return () => {
      cancelled = true;
    };
  }, [isOpen, repairInstitution, sourceTab]);

  const checkPlaidCompletion = useCallback(
    async (linkToken: string, quiet = false) => {
      if (!quiet) setCheckingPlaid(true);
      try {
        const res = await api.completePlaidLink(linkToken, quiet);
        if (res.status === 'linked' && res.institution && res.sync) {
          setPlaidSession(null);
          onLinked({ institution: res.institution, sync: res.sync });
          onClose();
          return;
        }
        if (res.status === 'updated') {
          setPlaidSession(null);
          onReconnected(res.institution?.name || repairInstitution?.name || 'Bank');
          onClose();
          return;
        }
        if (res.status === 'exited') {
          setPlaidSession(null);
          setError(res.message || 'Plaid Link session was canceled.');
        } else if (!quiet) {
          setError(res.message || 'Still waiting for Plaid sign-in to complete.');
        }
      } catch (err) {
        if (!quiet) {
          setError(err instanceof Error ? err.message : 'Failed to verify Plaid session.');
        }
      } finally {
        if (!quiet) setCheckingPlaid(false);
      }
    },
    [onLinked, onReconnected, onClose, repairInstitution]
  );

  // Auto-poll Plaid Hosted Link session every 3 seconds while open.
  useEffect(() => {
    if (!isOpen || !plaidSession) return;
    const timer = window.setInterval(() => {
      checkPlaidCompletion(plaidSession.link_token, true);
    }, 3000);
    return () => window.clearInterval(timer);
  }, [isOpen, plaidSession, checkPlaidCompletion]);

  if (!isOpen) return null;

  const handleLaunchPlaid = async () => {
    setSubmitting(true);
    setError(null);
    try {
      const tok = await api.createPlaidLinkToken(repairInstitution?.id);
      setPlaidSession(tok);
      if (tok.hosted_link_url) {
        window.open(tok.hosted_link_url, '_blank', 'noopener,noreferrer');
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to start Plaid Hosted Link.');
    } finally {
      setSubmitting(false);
    }
  };

  const handleSandboxQuickLink = async () => {
    setSubmitting(true);
    setError(null);
    try {
      const res = await api.sandboxQuickLink('ins_109508');
      onLinked(res);
      onClose();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Sandbox quick-link failed.');
    } finally {
      setSubmitting(false);
    }
  };

  const chooseInstitution = (inst: AvailableInstitution) => {
    setSelectedInst(inst);
    setSelectedAccIds(inst.accounts.map((a) => a.provider_account_id));
    setError(null);
  };

  const toggleAccount = (accId: string) => {
    setSelectedAccIds((prev) =>
      prev.includes(accId) ? prev.filter((id) => id !== accId) : [...prev, accId]
    );
  };

  const handleConfirmMock = async () => {
    if (!selectedInst || selectedAccIds.length === 0) return;
    setSubmitting(true);
    setError(null);
    try {
      const res = await api.linkBank(selectedInst.provider_institution_id, selectedAccIds);
      onLinked(res);
      onClose();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to link institution.');
    } finally {
      setSubmitting(false);
    }
  };

  const isProd = configStatus?.plaid_env === 'production';

  return (
    <div
      className="overlay"
      role="dialog"
      aria-modal="true"
      aria-labelledby="link-bank-title"
      onClick={(e) => {
        if (e.target === e.currentTarget && !submitting) onClose();
      }}
    >
      <div className="modal-panel">
        <div className="modal-header">
          <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
            {selectedInst && sourceTab === 'mock' && (
              <button
                type="button"
                className="icon-btn"
                aria-label="Back to bank list"
                onClick={() => setSelectedInst(null)}
                disabled={submitting}
              >
                <ArrowLeft size={16} />
              </button>
            )}
            <h2 id="link-bank-title" className="modal-title">
              {repairInstitution
                ? `Reconnect ${repairInstitution.name}`
                : selectedInst && sourceTab === 'mock'
                  ? `Connect ${selectedInst.name}`
                  : 'Link Bank Account'}
            </h2>
          </div>
          <button
            id="close-link-modal-btn"
            type="button"
            className="icon-btn"
            aria-label="Close modal"
            onClick={onClose}
            disabled={submitting}
          >
            <X size={17} />
          </button>
        </div>

        {/* Mode Switcher (Plaid vs Fake Demo Banks) */}
        {!repairInstitution && (
          <div className="segmented" style={{ width: '100%', marginBottom: 16 }}>
            <button
              id="link-tab-plaid"
              type="button"
              className={`segmented-btn ${sourceTab === 'plaid' ? 'active' : ''}`}
              style={{ flex: 1 }}
              onClick={() => {
                setSourceTab('plaid');
                setError(null);
              }}
            >
              Plaid {plaidAvailable ? (isProd ? '(Live)' : '(Sandbox)') : '(Setup)'}
            </button>
            <button
              id="link-tab-mock"
              type="button"
              className={`segmented-btn ${sourceTab === 'mock' ? 'active' : ''}`}
              style={{ flex: 1 }}
              onClick={() => {
                setSourceTab('mock');
                setError(null);
              }}
            >
              Fake Demo Banks
            </button>
          </div>
        )}

        {error && (
          <div
            style={{
              padding: '10px 12px',
              borderRadius: 10,
              background: 'var(--danger-bg)',
              color: 'var(--danger)',
              fontSize: 13,
              marginBottom: 14,
            }}
          >
            {error}
          </div>
        )}

        {sourceTab === 'plaid' ? (
          <div>
            {!plaidAvailable ? (
              <div
                style={{
                  padding: 16,
                  borderRadius: 12,
                  background: 'var(--bg-subtle)',
                  fontSize: 13.5,
                  color: 'var(--ink-secondary)',
                }}
              >
                <strong style={{ color: 'var(--ink-primary)' }}>
                  Plaid credentials aren&apos;t set on the backend yet.
                </strong>
                <p style={{ margin: '8px 0 0' }}>
                  Set <code>SPENDING_PLAID_CLIENT_ID</code>,{' '}
                  <code>SPENDING_PLAID_SECRET</code>, and{' '}
                  <code>SPENDING_PLAID_ENV=sandbox</code> (or <code>production</code>) and
                  restart the backend. You can still test with Fake Demo Banks in the other tab.
                </p>
              </div>
            ) : !plaidSession ? (
              <div>
                <div
                  style={{
                    display: 'flex',
                    alignItems: 'flex-start',
                    gap: 9,
                    padding: '11px 12px',
                    borderRadius: 10,
                    background: 'var(--accent-soft)',
                    color: 'var(--accent-ink)',
                    fontSize: 12.5,
                    marginBottom: 16,
                  }}
                >
                  <ShieldCheck size={17} style={{ flexShrink: 0, marginTop: 1 }} />
                  <div>
                    {repairInstitution ? (
                      <span>
                        <strong>Update Mode:</strong> Re-authenticates{' '}
                        {repairInstitution.name} in place without consuming a new Plaid Trial
                        slot or losing your transaction history.
                      </span>
                    ) : isProd ? (
                      <span>
                        <strong>Plaid Production Trial:</strong> Uses Plaid Hosted Link (supports
                        Chase, Amex, and Bilt OAuth directly). Currently using{' '}
                        <strong>
                          {configStatus?.linked_plaid_items ?? 0} /{' '}
                          {configStatus?.trial_item_limit ?? 10}
                        </strong>{' '}
                        slots.
                      </span>
                    ) : (
                      <span>
                        <strong>Plaid Sandbox:</strong> Unlimited free test banks. In Plaid
                        Hosted Link, sign in with <code>user_good</code> /{' '}
                        <code>pass_good</code> (or <code>user_transactions_dynamic</code>).
                      </span>
                    )}
                  </div>
                </div>

                <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
                  <button
                    id="launch-plaid-link-btn"
                    type="button"
                    className="btn btn-primary"
                    onClick={handleLaunchPlaid}
                    disabled={submitting}
                  >
                    <ExternalLink size={16} />
                    {submitting
                      ? 'Creating Plaid Session…'
                      : repairInstitution
                        ? 'Open Plaid Reconnect'
                        : 'Launch Plaid Hosted Link'}
                  </button>

                  {!repairInstitution && !isProd && (
                    <button
                      id="sandbox-quick-link-btn"
                      type="button"
                      className="btn btn-secondary"
                      onClick={handleSandboxQuickLink}
                      disabled={submitting}
                    >
                      <Sparkles size={15} />
                      Quick-Connect Sandbox Test Bank (1-Click)
                    </button>
                  )}
                </div>
              </div>
            ) : (
              <div>
                <div
                  style={{
                    padding: 14,
                    borderRadius: 12,
                    background: 'var(--bg-hover)',
                    border: '1px solid var(--border-hairline)',
                    marginBottom: 14,
                    fontSize: 13.5,
                  }}
                >
                  <div style={{ fontWeight: 600, marginBottom: 6 }}>
                    Complete bank sign-in on Plaid
                  </div>
                  <p style={{ margin: '0 0 12px', color: 'var(--ink-secondary)', fontSize: 13 }}>
                    1. Finish signing into your bank in the Plaid tab (if it didn&apos;t open
                    automatically, tap the button below).
                    <br />
                    2. Return here — SpendLedger checks automatically every 3 seconds, or tap{' '}
                    <strong>Finish &amp; Import</strong>.
                  </p>
                  <a
                    id="open-hosted-link-anchor"
                    href={plaidSession.hosted_link_url}
                    target="_blank"
                    rel="noopener noreferrer"
                    className="btn btn-secondary btn-sm"
                    style={{ textDecoration: 'none' }}
                  >
                    <ExternalLink size={14} />
                    Open Plaid Hosted Link
                  </a>
                </div>

                <div style={{ display: 'flex', justifyContent: 'space-between', gap: 8 }}>
                  <button
                    type="button"
                    className="btn btn-ghost"
                    onClick={() => setPlaidSession(null)}
                    disabled={checkingPlaid}
                  >
                    Start Over
                  </button>
                  <button
                    id="finish-plaid-link-btn"
                    type="button"
                    className="btn btn-primary"
                    onClick={() => checkPlaidCompletion(plaidSession.link_token, false)}
                    disabled={checkingPlaid}
                  >
                    <RefreshCw size={15} className={checkingPlaid ? 'spin' : ''} />
                    {checkingPlaid ? 'Checking Plaid…' : 'Finish & Import Accounts'}
                  </button>
                </div>
              </div>
            )}
          </div>
        ) : (
          <div>
            <div
              style={{
                display: 'flex',
                alignItems: 'center',
                gap: 8,
                padding: '9px 12px',
                borderRadius: 10,
                background: 'var(--bg-subtle)',
                color: 'var(--ink-secondary)',
                fontSize: 12.5,
                marginBottom: 16,
              }}
            >
              <ShieldCheck size={16} style={{ flexShrink: 0 }} />
              <span>
                Offline fake demo institutions — 6 months of deterministic fake data, zero API
                calls.
              </span>
            </div>

            {!selectedInst ? (
              <div>
                {loadingMock ? (
                  <p className="card-meta" style={{ textAlign: 'center', padding: '24px 0' }}>
                    Loading fake institutions…
                  </p>
                ) : (
                  institutions.map((inst) => (
                    <button
                      key={inst.provider_institution_id}
                      id={`link-inst-${inst.provider_institution_id}`}
                      type="button"
                      className="inst-option"
                      disabled={inst.already_linked}
                      onClick={() => chooseInstitution(inst)}
                    >
                      <div style={{ display: 'flex', alignItems: 'center', gap: 12, minWidth: 0 }}>
                        <div className="inst-badge" style={{ background: inst.accent_color }}>
                          {inst.name.charAt(0)}
                        </div>
                        <div style={{ minWidth: 0 }}>
                          <div style={{ fontWeight: 600, fontSize: 14.5 }}>{inst.name}</div>
                          <div style={{ fontSize: 12.5, color: 'var(--ink-secondary)' }}>
                            {inst.tagline}
                          </div>
                        </div>
                      </div>
                      {inst.already_linked ? (
                        <span className="pill pill-transfer">Linked</span>
                      ) : (
                        <span className="pill pill-channel">
                          {inst.accounts.length} {inst.accounts.length === 1 ? 'acct' : 'accts'}
                        </span>
                      )}
                    </button>
                  ))
                )}
              </div>
            ) : (
              <div>
                <p style={{ margin: '0 0 12px', fontSize: 13.5, color: 'var(--ink-secondary)' }}>
                  Select the accounts to import into SpendLedger:
                </p>

                {selectedInst.accounts.map((acc) => {
                  const checked = selectedAccIds.includes(acc.provider_account_id);
                  return (
                    <div
                      key={acc.provider_account_id}
                      id={`select-acc-${acc.provider_account_id}`}
                      className={`acc-check-row ${checked ? 'selected' : ''}`}
                      role="checkbox"
                      aria-checked={checked}
                      tabIndex={0}
                      onClick={() => toggleAccount(acc.provider_account_id)}
                      onKeyDown={(e) => {
                        if (e.key === ' ' || e.key === 'Enter') {
                          e.preventDefault();
                          toggleAccount(acc.provider_account_id);
                        }
                      }}
                    >
                      <div style={{ display: 'flex', alignItems: 'center', gap: 11 }}>
                        <div
                          style={{
                            width: 22,
                            height: 22,
                            borderRadius: 6,
                            border: checked ? 'none' : '1.5px solid var(--border-strong)',
                            background: checked ? 'var(--accent)' : 'var(--bg-surface)',
                            color: 'var(--accent-foreground)',
                            display: 'flex',
                            alignItems: 'center',
                            justifyContent: 'center',
                          }}
                        >
                          {checked && <Check size={14} strokeWidth={2.5} />}
                        </div>
                        <div>
                          <div style={{ fontWeight: 600, fontSize: 14 }}>{acc.name}</div>
                          <div
                            style={{
                              fontSize: 12,
                              color: 'var(--ink-secondary)',
                              display: 'flex',
                              alignItems: 'center',
                              gap: 5,
                            }}
                          >
                            {acc.type === 'credit' ? (
                              <CreditCard size={12} />
                            ) : (
                              <Landmark size={12} />
                            )}
                            <span>
                              {acc.type === 'credit' ? 'Credit Card' : 'Checking'} •••• {acc.mask}
                            </span>
                          </div>
                        </div>
                      </div>
                      <div className="tabular" style={{ fontWeight: 600, fontSize: 14 }}>
                        {formatCurrency(acc.current_balance)}
                      </div>
                    </div>
                  );
                })}

                <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 8, marginTop: 18 }}>
                  <button
                    type="button"
                    className="btn btn-secondary"
                    onClick={() => setSelectedInst(null)}
                    disabled={submitting}
                  >
                    Back
                  </button>
                  <button
                    id="confirm-link-bank-btn"
                    type="button"
                    className="btn btn-primary"
                    onClick={handleConfirmMock}
                    disabled={submitting || selectedAccIds.length === 0}
                  >
                    {submitting ? 'Importing History…' : `Connect & Sync (${selectedAccIds.length})`}
                  </button>
                </div>
              </div>
            )}
          </div>
        )}
      </div>
    </div>
  );
}
