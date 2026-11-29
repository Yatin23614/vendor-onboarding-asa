import { statusLabel } from '../api.js'

export default function StatusChip({ status, pendingKind }) {
  const tone = status === 'pending' ? (pendingKind === 'internal_review' ? 'review' : 'vendor') : status
  return <span className={`chip chip-${tone}`}>{statusLabel(status, pendingKind)}</span>
}
