// Placeholder landing page for vendors. The real portal pages replace it.
import { useAuth } from '../../auth.jsx'

export default function PortalHome() {
  const { user } = useAuth()
  return (
    <div className="page narrow">
      <h1>Your company</h1>
      <p className="lede">{user?.company_name ? `${user.company_name}: ` : ''}your onboarding will show up here.</p>
    </div>
  )
}
