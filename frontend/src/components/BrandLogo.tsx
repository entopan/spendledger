interface BrandLogoProps {
  size?: number;
}

export function BrandLogo({ size = 34 }: BrandLogoProps) {
  const iconSize = Math.round(size * 0.56);
  const radius = Math.round(size * 0.28);

  return (
    <span
      className="brand-logo-badge"
      aria-hidden="true"
      style={{ width: size, height: size, borderRadius: radius }}
    >
      <svg
        width={iconSize}
        height={iconSize}
        viewBox="0 0 24 24"
        fill="none"
        stroke="currentColor"
        strokeWidth="2.3"
        strokeLinecap="round"
        strokeLinejoin="round"
      >
        <path d="M4 19V5" />
        <path d="M8 19v-5" />
        <path d="M12 19v-8" />
        <path d="M16 19v-11" />
        <path d="M20 19v-14" />
      </svg>
    </span>
  );
}
