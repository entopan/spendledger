import { ChevronRight, CreditCard, Landmark } from 'lucide-react';
import { formatCurrency } from '../api/client';
import type { AccountType } from '../types/finance';

interface WalletCardTileProps {
  name: string;
  institutionName: string;
  mask: string;
  accountType: AccountType;
  amount: number;
  amountLabel: string;
  subLabel?: string;
  compact?: boolean;
  onClick?: () => void;
}

type CardFinish = 'bilt' | 'platinum' | 'gold' | 'sapphire' | 'checking' | 'graphite';

function detectCardFinish(name: string, institutionName: string, accountType: AccountType): CardFinish {
  if (accountType === 'depository') return 'checking';
  const text = `${name} ${institutionName}`.toLowerCase();
  if (text.includes('bilt')) return 'bilt';
  if (text.includes('platinum') || text.includes('amex') || text.includes('american express')) {
    return 'platinum';
  }
  if (text.includes('gold')) return 'gold';
  if (
    text.includes('chase') ||
    text.includes('sapphire') ||
    text.includes('capital one') ||
    text.includes('venture') ||
    text.includes('citi')
  ) {
    return 'sapphire';
  }
  return 'graphite';
}

export function WalletCardTile({
  name,
  institutionName,
  mask,
  accountType,
  amount,
  amountLabel,
  subLabel,
  compact = false,
  onClick,
}: WalletCardTileProps) {
  const finish = detectCardFinish(name, institutionName, accountType);

  return (
    <button
      type="button"
      className={`wallet-card-tile wallet-finish-${finish} ${compact ? 'wallet-card-compact' : ''}`}
      onClick={onClick}
    >
      <div className="wallet-card-sheen" aria-hidden="true" />
      <div className="wallet-card-top">
        <div className="wallet-card-brand">
          <span className="wallet-card-inst">{institutionName}</span>
          <span className="wallet-card-name">{name}</span>
        </div>
        <div className="wallet-card-icon-wrap">
          {accountType === 'credit' ? <CreditCard size={15} /> : <Landmark size={15} />}
          <span className="wallet-card-mask tabular">••{mask || '0000'}</span>
        </div>
      </div>

      <div className="wallet-card-bottom">
        <div>
          <div className="wallet-card-label">{amountLabel}</div>
          <div className="wallet-card-amount tabular">{formatCurrency(amount)}</div>
        </div>
        <div className="wallet-card-cta">
          {subLabel && <span className="wallet-card-sub tabular">{subLabel}</span>}
          <ChevronRight size={15} />
        </div>
      </div>
    </button>
  );
}
