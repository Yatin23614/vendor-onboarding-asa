// Small pieces used both by the stage panels and by the verdict.

export const PERCENT = (n) => `${Math.round(n * 100)}%`

export function Fact({ k, v }) {
  return (
    <>
      <dt>{k}</dt>
      <dd>{v || <span className="missing">Not given</span>}</dd>
    </>
  )
}

export function Email({ message }) {
  return (
    <div className="email">
      <p><span className="muted">To</span> {message.to}</p>
      <p><span className="muted">Subject</span> {message.subject}</p>
      <pre>{message.body}</pre>
    </div>
  )
}
