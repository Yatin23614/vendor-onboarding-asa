// The browser tab's title for each page ("Dashboard - Vendor onboarding"), WCAG 2.4.2. A page passes null while
// it is still loading what its title names, and the title then stays as it was.
import { useEffect } from 'react'

export const APP_NAME = 'Vendor onboarding | Zamp.ai'

export default function useTitle(title) {
  useEffect(() => {
    if (title) document.title = `${title} - ${APP_NAME}`
  }, [title])
}
