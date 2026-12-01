// Pip, drawn inline (the page's CSP allows no external files). No text inside it: the mood is also on the
// parent as data-mood, and the words are in the speech bubble.
export default function PipFace({ mood = 'idle', size = 44 }) {
  const happy = mood === 'happy'
  const worried = mood === 'worried'
  const thinking = mood === 'thinking'
  return (
    <svg className={`pip pip-${mood}`} width={size} height={size} viewBox="0 0 64 64" aria-hidden="true" focusable="false">
      <g className="pip-body">
        <circle className="pip-ear" cx="15" cy="17" r="7" />
        <circle className="pip-ear" cx="49" cy="17" r="7" />
        <circle className="pip-head" cx="32" cy="36" r="24" />
        <ellipse className="pip-cheek" cx="18" cy="42" rx="4.5" ry="3" />
        <ellipse className="pip-cheek" cx="46" cy="42" rx="4.5" ry="3" />
        {happy ? (
          <>
            <path className="pip-line" d="M20 34 Q24 28 28 34" />
            <path className="pip-line" d="M36 34 Q40 28 44 34" />
            <path className="pip-line" d="M24 42 Q32 52 40 42" />
          </>
        ) : (
          <>
            <g className="pip-eyes">
              <ellipse className="pip-eye" cx="24" cy="33" rx="3.2" ry="4" />
              <ellipse className="pip-eye" cx="40" cy="33" rx="3.2" ry="4" />
            </g>
            {worried && (
              <>
                <path className="pip-line" d="M19 28 L28 24" />
                <path className="pip-line" d="M45 28 L36 24" />
              </>
            )}
            {worried && <path className="pip-line" d="M26 47 Q32 42 38 47" />}
            {thinking && <circle className="pip-mouth" cx="32" cy="45" r="2.6" />}
            {!worried && !thinking && <path className="pip-line" d="M26 44 Q32 49 38 44" />}
          </>
        )}
      </g>
      {thinking && (
        <g className="pip-dots">
          <circle className="pip-dot" cx="40" cy="6" r="3" />
          <circle className="pip-dot" cx="48" cy="6" r="3" />
          <circle className="pip-dot" cx="56" cy="6" r="3" />
        </g>
      )}
    </svg>
  )
}
