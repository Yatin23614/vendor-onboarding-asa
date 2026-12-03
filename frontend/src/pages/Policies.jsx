import { useEffect, useRef } from 'react'
import { Link, NavLink, useNavigate, useParams } from 'react-router-dom'
import { useAuth } from '../auth.jsx'
import Logo from '../components/Logo.jsx'
import { CORPORATE, LICENSES, POLICIES, POLICY_SETTINGS, POLICY_UPDATED, policyPath } from '../policies.js'
import useTitle from '../useTitle.js'

function ExternalLink({ href, children }) {
  return <a href={href} target="_blank" rel="noopener noreferrer">{children}<span className="sr-only"> (opens in a new tab)</span></a>
}

function PolicyContact({ subject = 'Website policy enquiry' }) {
  return (
    <div className="policy-contact">
      <h2>Need to get in touch?</h2>
      <p>For your submission, use the procurement contact in your invitation or signed-in portal.</p>
      {POLICY_SETTINGS.email ? (
        <a className="button primary" href={`mailto:${POLICY_SETTINGS.email}?subject=${encodeURIComponent(subject)}`}>{POLICY_SETTINGS.email}</a>
      ) : (
        <ExternalLink href={CORPORATE.contact}>Contact the Zamp.ai team</ExternalLink>
      )}
      <p className="small muted">Please do not include passwords, full bank details or sensitive attachments in an initial message.</p>
    </div>
  )
}

function OperatorDetails() {
  return (
    <dl className="policy-operator">
      <dt>Project operator</dt><dd>{POLICY_SETTINGS.operator}</dd>
      <dt>Corporate website</dt><dd><ExternalLink href={CORPORATE.website}>Zamp.ai</ExternalLink></dd>
      <dt>Legal name in the corporate notice</dt><dd><ExternalLink href={CORPORATE.privacy}>Varni Labs — corporate privacy notice</ExternalLink></dd>
      {POLICY_SETTINGS.email && <><dt>Policy contact</dt><dd><a href={`mailto:${POLICY_SETTINGS.email}`}>{POLICY_SETTINGS.email}</a></dd></>}
      {POLICY_SETTINGS.address && <><dt>Correspondence address</dt><dd>{POLICY_SETTINGS.address}</dd></>}
      {POLICY_SETTINGS.country && <><dt>Country</dt><dd>{POLICY_SETTINGS.country}</dd></>}
    </dl>
  )
}

function StorageNotice({ table }) {
  return (
    <>
      <div className="policy-table"><table><caption>Browser storage used by this portal</caption><thead><tr>{table.headings.map((h) => <th scope="col" key={h}>{h}</th>)}</tr></thead><tbody>{table.rows.map((row) => <tr key={row[0]}>{row.map((cell, i) => i === 0 ? <th scope="row" key={cell}>{cell}</th> : <td key={cell}>{cell}</td>)}</tr>)}</tbody></table></div>
      <dl className="policy-storage-cards" aria-label="Browser storage used by this portal">{table.rows.map((row) => (
        <div key={row[0]}><dt>{row[0]}</dt><dd><strong>{table.headings[1]}</strong><p>{row[1]}</p><strong>{table.headings[2]}</strong><p>{row[2]}</p></dd></div>
      ))}</dl>
    </>
  )
}

export default function Policies() {
  const { slug } = useParams()
  const navigate = useNavigate()
  const { user, demo } = useAuth()
  const heading = useRef(null)
  const policy = POLICIES.find((p) => p.slug === slug)
  const title = !slug ? 'Policy center' : policy?.title || 'Policy not found'
  useTitle(title)
  useEffect(() => { heading.current?.focus({ preventScroll: true }) }, [slug])

  return (
    <div className="page policy-page">
      {!user && <header className="policy-brand-row"><Link to="/login" className="wordmark"><Logo size={23} /></Link><Link className="button" to="/login">Sign in</Link></header>}
      <header className="policy-heading">
        <p className="eyebrow">Zamp.ai · Vendor onboarding</p>
        <h1 ref={heading} tabIndex={-1}>{title}</h1>
        <p className="lede">{policy?.summary || 'Clear information about this workspace, your information and your rights.'}</p>
        <p className="policy-updated">Portal notices updated {POLICY_UPDATED}</p>
      </header>
      {demo && <p className="policy-demo">Demonstration environment. Use example company details and documents only.</p>}
      {!slug ? (
        <>
          <div className="policy-cards">{POLICIES.map((p) => <Link className="policy-card" key={p.slug} to={policyPath(p.slug)}><h2>{p.title}</h2><p>{p.summary}</p><span>Read notice</span></Link>)}</div>
          <PolicyContact />
        </>
      ) : !policy ? (
        <section className="panel notice"><h2>This policy page does not exist</h2><Link to="/policies">Browse all policies</Link></section>
      ) : (
        <div className="policy-layout">
          <aside className="policy-sidebar">
            <label className="policy-picker"><span>Choose a policy</span><select value={slug} onChange={(e) => navigate(policyPath(e.target.value))}>{POLICIES.map((p) => <option key={p.slug} value={p.slug}>{p.title}</option>)}</select></label>
            <nav className="policy-page-links" aria-label="Policy pages"><Link className="policy-all" to="/policies">All policies</Link>{POLICIES.map((p) => <NavLink key={p.slug} to={policyPath(p.slug)}>{p.title}</NavLink>)}</nav>
            <nav className="policy-contents" aria-label="On this page"><h2>On this page</h2>{policy.sections.map((s) => <a key={s.id} href={`#${s.id}`}>{s.title}</a>)}</nav>
          </aside>
          <article className="policy-article" aria-label={policy.title}>
            {policy.corporate && <p className="policy-corporate">Company policy: <ExternalLink href={policy.corporate.href}>{policy.corporate.label}</ExternalLink>. The notes below describe this portal; separate business agreements and mandatory local rights still apply.</p>}
            {policy.sections.map((section) => (
              <section key={section.id} id={section.id} className="policy-section">
                <h2>{section.title}</h2>
                {section.paragraphs?.map((p) => <p key={p}>{p}</p>)}
                {section.id === 'retention' && POLICY_SETTINGS.retention && <p>{POLICY_SETTINGS.retention}</p>}
                {section.bullets && <ul>{section.bullets.map((p) => <li key={p}>{p}</li>)}</ul>}
                {section.table && <StorageNotice table={section.table} />}
                {section.licenses && <ul className="policy-licenses">{LICENSES.map((item) => <li key={item.name}><strong>{item.name}</strong><span>{item.license}</span><a href={item.href} target="_blank" rel="noopener noreferrer">Read license<span className="sr-only"> for {item.name} (opens in a new tab)</span></a></li>)}</ul>}
                {section.operator && <OperatorDetails />}
              </section>
            ))}
            <PolicyContact subject={`${policy.title} enquiry`} />
          </article>
        </div>
      )}
    </div>
  )
}
