// Original decorative artwork, drawn in CSS; no tracking or external assets.
export default function FlowArt({ className = '' }) {
  return (
    <div className={`flow-art ${className}`} aria-hidden="true">
      <div className="flow-orbit orbit-cyan" />
      <div className="flow-orbit orbit-violet" />
      <div className="flow-orbit orbit-lime" />
      <div className="flow-core"><span /><span /><span /></div>
    </div>
  )
}
