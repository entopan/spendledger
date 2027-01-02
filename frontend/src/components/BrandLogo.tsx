import brandLogoSrc from '../assets/brand-logo.png';

interface BrandLogoProps {
  size?: number;
}

export function BrandLogo({ size = 34 }: BrandLogoProps) {
  const radius = Math.round(size * 0.24);

  return (
    <span
      className="brand-logo-badge"
      aria-hidden="true"
      style={{ width: size, height: size, borderRadius: radius }}
    >
      <img
        src={brandLogoSrc}
        alt=""
        width={size}
        height={size}
        className="brand-logo-img"
        decoding="async"
      />
    </span>
  );
}
