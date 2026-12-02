// The vendor-facing status word as a chip (the existing tones), and one plain line for each word.
export const STATUS_LINE = {
  Received: 'We have your details and will start checking them shortly.',
  'Being checked': "We are checking your details and documents. You don't need to do anything yet.",
  'We need something from you': 'Please send the correction described in the latest message below.',
  Approved: 'You are approved. Thank you for sending your details.',
  'Not approved': "We couldn't accept this submission.",
}
export const NEEDS_YOU_LINE = 'Please fix or send the items below, then send the correction at the bottom of this page.'

// After "Not approved": the one next step, in the same words whatever the reason (never why).
export function NotApprovedNext({ contact, reference }) {
  return (
    <div className="next-step">
      <p>
        <b>What you can do:</b> if you have questions, contact the procurement team
        {contact ? <> at <a href={`mailto:${contact}?subject=${encodeURIComponent(`Submission ${reference}`)}`}>{contact}</a></> : ''}
        {' '}and give your reference <b className="mono-num">{reference}</b>. Sending the same details again will give the same result.
      </p>
      {contact && (
        <a className="button" href={`mailto:${contact}?subject=${encodeURIComponent(`Submission ${reference}`)}`}>Contact procurement</a>
      )}
    </div>
  )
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
