import { useId } from 'react';

interface BrandLogoProps {
  size?: number;
}

export function BrandLogo({ size = 34 }: BrandLogoProps) {
  const uid = useId();
  const radius = Math.round(size * 0.25);

  return (
    <span
      className="brand-logo-badge"
      aria-hidden="true"
      style={{ width: size, height: size, borderRadius: radius }}
    >
      <svg
        width={size}
        height={size}
        viewBox="0 0 64 64"
        fill="none"
        xmlns="http://www.w3.org/2000/svg"
        style={{ display: 'block' }}
      >
        <defs>
          <linearGradient id={`${uid}-bg`} x1="32" y1="0" x2="32" y2="64" gradientUnits="userSpaceOnUse">
            <stop offset="0%" stopColor="#252832" />
            <stop offset="100%" stopColor="#0f1117" />
          </linearGradient>
          <linearGradient id={`${uid}-lpage`} x1="11" y1="32" x2="32" y2="32" gradientUnits="userSpaceOnUse">
            <stop offset="0%" stopColor="#ffffff" />
            <stop offset="82%" stopColor="#ffffff" />
            <stop offset="100%" stopColor="#eceff4" />
          </linearGradient>
          <linearGradient id={`${uid}-rpage`} x1="32" y1="32" x2="53" y2="32" gradientUnits="userSpaceOnUse">
            <stop offset="0%" stopColor="#dfe5ee" />
            <stop offset="22%" stopColor="#f2f5f9" />
            <stop offset="100%" stopColor="#fafbfd" />
          </linearGradient>
        </defs>
        <rect width="64" height="64" fill={`url(#${uid}-bg)`} />
        <path
          d="M9.5 22.2C9.5 20.8 10.6 19.7 12 19.7H52C53.4 19.7 54.5 20.8 54.5 22.2V45.6C54.5 47.0 53.4 48.1 52 48.1C43.2 47.9 37.0 48.7 32 51.0C27.0 48.7 20.8 47.9 12 48.1C10.6 48.1 9.5 47.0 9.5 45.6V22.2Z"
          fill="#3c4352"
        />
        <path
          d="M13.8 16.0C21.5 15.7 27.6 16.8 32 20.1V47.6C27.6 44.5 21.5 43.4 13.8 43.7C12.5 43.7 11.6 42.8 11.6 41.5V18.2C11.6 16.9 12.5 16.0 13.8 16.0Z"
          fill={`url(#${uid}-lpage)`}
        />
        <path
          d="M50.2 16.0C42.5 15.7 36.4 16.8 32 20.1V47.6C36.4 44.5 42.5 43.4 50.2 43.7C51.5 43.7 52.4 42.8 52.4 41.5V18.2C52.4 16.9 51.5 16.0 50.2 16.0Z"
          fill={`url(#${uid}-rpage)`}
        />
        <line x1="32" y1="20.1" x2="32" y2="47.6" stroke="rgba(15,23,42,0.16)" strokeWidth="0.9" />
        <path d="M21.8 22.8V29.4M18.5 26.1H25.1" stroke="#22c55e" strokeWidth="2.2" strokeLinecap="round" />
        <rect x="16.2" y="33.8" width="11.2" height="2.0" rx="1.0" fill="#cbd5e1" />
        <rect x="16.2" y="37.8" width="7.8" height="2.0" rx="1.0" fill="#dde4ed" />
        <path d="M38.9 26.1H45.5" stroke="#f06452" strokeWidth="2.2" strokeLinecap="round" />
        <rect x="36.6" y="33.8" width="11.2" height="2.0" rx="1.0" fill="#c1cbd8" />
        <rect x="36.6" y="37.8" width="7.8" height="2.0" rx="1.0" fill="#d3dce7" />
      </svg>
    </span>
  );
}
