// Official company wordmark, self-hosted. See /policies/trademarks for attribution.
import wordmark from '../assets/zamp-official-white.svg'

export default function Logo({ size = 24, className = '' }) {
  return (
    <span className={`logo ${className}`.trim()}>
      <img className="logo-image" src={wordmark} width={Math.round(size * 101 / 23)} height={size} alt="Zamp.ai" />
      <span className="wordmark-text">Vendor onboarding</span>
    </span>
  )
}
