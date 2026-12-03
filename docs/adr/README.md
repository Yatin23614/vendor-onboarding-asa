# Architecture decisions

| # | Decision | Status |
|---|---|---|
| 0001 | The LLM reads, rules decide (see the README's design decisions) | Accepted |
| [0002](0002-local-models-first-llm-last.md) | Local models first, the LLM last, without losing correctness | Accepted (gate table changed by 0009) |
| [0003](0003-storage-per-use-case.md) | A store for each kind of data: Postgres, object storage, DuckDB | Accepted |
| [0004](0004-ui-glass-layer-over-calm-content.md) | Apple-style interface: glass controls over solid content | Accepted |
| [0005](0005-login-and-roles.md) | Sign-in with three roles: scrypt, cookie sessions, checks on the server | Accepted |
| [0006](0006-vendor-portal-and-pet.md) | Vendor sign-up, a vendor portal, and the helper pet Pip: two small networks and BM25 help search | Accepted |
| [0007](0007-real-data-checks-and-bank-changes.md) | Real-data checks that only report facts, drafts, two-person bank changes and expiry reminders | Accepted (outside services changed by 0009) |
| [0008](0008-live-document-check.md) | A live document check on upload: advisory, local readers only, never stored | Accepted |
| [0009](0009-india-only.md) | India-only vendors: other countries removed, old records still open | Superseded by 0011 |
| [0010](0010-bank-fields.md) | Bank fields: IFSC auto-fill, bank name against the IFSC bank, account length by bank | Accepted |
| [0011](0011-country-aware-onboarding.md) | Country-aware onboarding: India, the US, the UK and Germany from one country table | Accepted |
| [0012](0012-authenticity-checks.md) | Authenticity checks: digital signatures, editing traces, reuse across applicants, and a learned score in shadow | Accepted |
| [0013](0013-authenticity-byte-integrity.md) | Preserve PDF bytes, require full signature coverage, and inspect decoded XMP | Accepted |
| [0014](0014-reference-inspired-interface.md) | Reference-inspired dark grid, typography and shared interface theme | Accepted |
| [0015](0015-public-policies-and-zamp-brand.md) | Zamp.ai branding, site-wide footer and public policy notices | Accepted |

0002 to 0004 were built on 2026-11-29, in this order: 0002 first (biggest gain, and the demo stops needing a warm cache), then 0004 (what the video shows), then 0003 (matters for production, invisible in a demo). 0005 (sign-in) came last, because a live site needs it.

0006 (vendor portal and Pip) was built on 2026-12-01.

0007 (outside checks, drafts, bank changes and reminders) was built on 2026-12-01, after 0006.

0008 (the live document check) was built on 2026-12-02.

0009 (India-only) was built on 2026-12-02, after 0008.

0010 (bank fields) was built on 2026-12-02, after 0009.

0011 (country-aware onboarding) was built on 2026-12-03, after 0010. It supersedes 0009.

0012 (authenticity checks) was built on 2026-12-03, after 0011.
