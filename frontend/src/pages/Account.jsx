// Placeholder: Task 8 replaces this with the real account page.
import { useAuth } from '../auth.jsx'

export default function Account() {
  const { user } = useAuth()
  return (
    <div className="page narrow">
      <h1>Your account</h1>
      <p className="lede">Signed in as {user?.name} ({user?.role}).</p>
    </div>
  )
}
