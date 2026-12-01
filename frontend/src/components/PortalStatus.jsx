// The vendor-facing status word as a chip (the existing tones), and one plain line for each word.
export const STATUS_LINE = {
  Received: 'We have your details and will start checking them shortly.',
  'Being checked': "We are checking your details and documents. You don't need to do anything yet.",
  'We need something from you': 'Please send the correction described in the latest message below.',
  Approved: 'You are approved. Thank you for sending your details.',
  'Not approved': "We couldn't approve this submission. If you have questions, reply to the email we sent you.",
}
const TONE = { Received: 'running', 'Being checked': 'running', 'We need something from you': 'vendor', Approved: 'approved', 'Not approved': 'rejected' }
export const isWorking = (word) => word === 'Received' || word === 'Being checked'

export default function PortalChip({ word }) {
  return <span className={`chip chip-${TONE[word] || 'running'}`}>{word}</span>
}

export const dateOf = (iso) => {
  const d = new Date(iso)
  return Number.isNaN(d.getTime()) ? '' : d.toLocaleDateString('en-GB', { day: 'numeric', month: 'short', year: 'numeric' })
}
