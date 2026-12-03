// Validate a same-site path. Sign-in uses the fixed dashboard destinations below.
// Control characters are refused too: browsers drop tabs and newlines, so "/\t/evil" would become "//evil".
export function safeNext(next) {
  if (typeof next !== 'string') return '/'
  if (/[\x00-\x1f\x7f]/.test(next)) return '/'
  if (!next.startsWith('/') || next.startsWith('//') || next.startsWith('/\\')) return '/'
  return next
}

// A new sign-in starts at the role's dashboard, regardless of a saved/deep-linked path.
// Existing account guards still enforce mandatory password changes.
export function landing(user) {
  return user?.role === 'vendor' ? '/portal' : '/'
}
