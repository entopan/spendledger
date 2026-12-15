interface MerchantAvatarProps {
  name: string;
  color: string;
  size?: 'sm' | 'md';
  muted?: boolean;
}

function getInitials(raw: string): string {
  const cleaned = (raw || '')
    .replace(/[^A-Za-z0-9\s&]/g, ' ')
    .trim();
  if (!cleaned) return '•';
  const words = cleaned.split(/\s+/).filter((w) => w && w !== '&' && w.toLowerCase() !== 'the');
  if (words.length >= 2) {
    return `${words[0][0]}${words[1][0]}`.toUpperCase();
  }
  const single = words[0] || cleaned;
  return single.slice(0, 2).toUpperCase();
}

export function MerchantAvatar({
  name,
  color,
  size = 'md',
  muted = false,
}: MerchantAvatarProps) {
  const initials = getInitials(name);
  const bgColor = muted ? 'var(--bg-subtle)' : `color-mix(in srgb, ${color} 15%, transparent)`;
  const fgColor = muted ? 'var(--ink-muted)' : color;
  const ringColor = muted
    ? 'var(--border-hairline)'
    : `color-mix(in srgb, ${color} 24%, transparent)`;

  return (
    <span
      className={`merchant-avatar merchant-avatar-${size}`}
      aria-hidden="true"
      style={{
        background: bgColor,
        color: fgColor,
        boxShadow: `inset 0 0 0 1px ${ringColor}`,
      }}
    >
      {initials}
    </span>
  );
}
