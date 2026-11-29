// Where to go after signing in. Only a path on this site is allowed, never another address.
export function safeNext(next) {
  if (typeof next !== 'string') return '/'
  if (!next.startsWith('/') || next.startsWith('//') || next.startsWith('/\\')) return '/'
  return next
}
