import { Link } from 'react-router-dom'
import Logo from './Logo.jsx'
import { CORPORATE, FOOTER_GROUPS, POLICIES, POLICY_SETTINGS, policyPath } from '../policies.js'

export default function Footer() {
  return (
    <footer className="site-footer" aria-label="Site information">
      <div className="footer-top">
        <div className="footer-brand">
          <Link to="/policies" className="footer-wordmark"><Logo size={23} /></Link>
          <p>A Zamp.ai workspace for stronger<br />business partnerships.</p>
          <a href={CORPORATE.website} target="_blank" rel="noopener noreferrer">Visit Zamp.ai<span className="sr-only"> (opens in a new tab)</span></a>
        </div>
        {FOOTER_GROUPS.map((group) => (
          <nav key={group.title} aria-label={`${group.title} policies`}>
            <h2>{group.title}</h2>
            <ul>{group.slugs.map((slug) => {
              const policy = POLICIES.find((p) => p.slug === slug)
              return <li key={slug}><Link to={policyPath(slug)}>{policy.title}</Link></li>
            })}</ul>
          </nav>
        ))}
      </div>
      <div className="footer-bottom">
        <p>© {new Date().getFullYear()} {POLICY_SETTINGS.operator}. Third-party rights remain with their owners.</p>
        <Link to="/policies">Policy center</Link>
      </div>
    </footer>
  )
}
