// The product mark: a gate open on one side, and a tick whose long arm passes out through the opening
// (a vendor checked and let through). The gate takes the text colour and the tick the accent colour, from the
// tokens in index.css, so it follows light, dark and more-contrast. Source: src/assets/logo-mark.svg.
// The mark is decorative: the product name always sits beside it as text.
export function LogoMark({ size = 24 }) {
  return (
    <svg className="logo-mark" viewBox="0 0 24 24" width={size} height={size} aria-hidden="true" focusable="false"
         fill="none" strokeLinecap="round" strokeLinejoin="round">
      <path className="logo-gate" d="M13 4.5H7.5a3 3 0 0 0-3 3v9a3 3 0 0 0 3 3H13" strokeWidth="2.2" />
      <path className="logo-tick" d="M8.5 12.2l3 3L20 5.5" strokeWidth="2.4" />
    </svg>
  )
}

export default function Logo({ size = 24, className = '' }) {
  return (
    <span className={`logo ${className}`.trim()}>
      <LogoMark size={size} />
      <span className="wordmark-text">Vendor onboarding</span>
    </span>
  )
}
