import assert from 'node:assert/strict'
import { existsSync, readFileSync } from 'node:fs'
import { CORPORATE, FOOTER_GROUPS, LICENSES, POLICIES, policyPath, policySettings } from '../src/policies.js'

const slugs = POLICIES.map((p) => p.slug)
assert.equal(new Set(slugs).size, slugs.length)
const linked = FOOTER_GROUPS.flatMap((g) => g.slugs)
assert.equal(new Set(linked).size, linked.length)
assert.deepEqual([...linked].sort(), [...slugs].sort(), 'Every footer link has a policy, and every policy is linked')
for (const p of POLICIES) {
  assert.match(policyPath(p.slug), /^\/policies\/[a-z-]+$/)
  assert.equal(new Set(p.sections.map((s) => s.id)).size, p.sections.length, p.title)
  assert.ok(p.title && p.summary && p.sections.length)
  for (const s of p.sections) assert.ok(s.id && s.title && (s.paragraphs?.length || s.bullets?.length))
}
console.log('ok  Footer destinations, policy routes, and section anchors are complete')
for (const href of Object.values(CORPORATE).filter((v) => v.startsWith('http'))) {
  const url = new URL(href)
  assert.equal(url.protocol, 'https:')
  assert.equal(url.hostname, 'www.zamp.ai')
}
console.log('ok  Corporate links point to the official HTTPS website')
assert.equal(policySettings({}).operator, 'Zamp.ai')
assert.equal(policySettings({ VITE_POLICY_CONTACT_EMAIL: ' policy@example.test ' }).email, 'policy@example.test')
for (const email of ['javascript:alert(1)', 'a@example.test\r\nBcc:b@example.test', 'not an email', 'a@example.test?subject=x']) {
  assert.equal(policySettings({ VITE_POLICY_CONTACT_EMAIL: email }).email, '')
}
assert.equal(policySettings({}).email, '', 'No invented policy email')
assert.equal(policySettings({}).country, '', 'No invented jurisdiction')
console.log('ok  Public contact configuration rejects unsafe email values and has honest fallbacks')
for (const item of LICENSES) {
  const path = new URL('../public' + item.href, import.meta.url)
  assert.ok(existsSync(path), item.href)
  const text = readFileSync(path, 'utf8')
  assert.match(text, /(?:MIT|Permission is hereby granted|SIL OPEN FONT LICENSE)/i)
  assert.doesNotMatch(text, /<!doctype html>/i)
}
console.log('ok  License links have actual license text under the public asset path')
