// Where to go after signing in. Only a path on this site is allowed, never another address.
// Control characters are refused too: browsers drop tabs and newlines, so "/\t/evil" would become "//evil".
export function safeNext(next) {
  if (typeof next !== 'string') return '/'
  if (/[\x00-\x1f\x7f]/.test(next)) return '/'
  if (!next.startsWith('/') || next.startsWith('//') || next.startsWith('/\\')) return '/'
  return next
}

// Where a person goes after signing in or signing up. A vendor only has the portal, so a staff path
// (or none) becomes /portal; staff keep the path they asked for.
export function landing(user, next) {
  const path = safeNext(next)
  if (user?.role !== 'vendor') return path
  return path === '/portal' || path.startsWith('/portal/') || path.startsWith('/portal?') || path === '/account' ? path : '/portal'
}
