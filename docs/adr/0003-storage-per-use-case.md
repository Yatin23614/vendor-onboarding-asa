# ADR-0003: A store for each kind of data

**Status:** Accepted (built 2026-11-29: all 122 tests pass on SQLite and on Postgres 16)

**As built, and where it differs from the plan below:**
- One `conn().execute()` for both databases rather than a separate interface per table. The app's SQL is written once, in SQLite style, and `db.to_postgres` translates the few differences. That kept the change small and the same tests prove both.
- The decision's writes (vendor, email, final status, audit lines) are one transaction at the end of the run. The stages before it only work out what to write, because SQLite allows one writer at a time and holding it during the visible stages would stall the live view. Vendor IDs are reserved with an in-process lock. Several app servers on one Postgres would need a sequence instead.
- The audit guard is a trigger (refuses UPDATE, DELETE and TRUNCATE, on both databases) plus a restricted Postgres role (`deploy/postgres-roles.sql`), checked by running the app as that role.
- The recheck re-runs the outside-list checks (tax registry, sanctions) against the run's snapshots and against today's. Vendor-master checks are not replayed, because the vendor master includes the vendor itself once approved.
- The Parquet warehouse powers `/api/analytics` (history by day, top problems, share read without the LLM). The dashboard's live numbers still come from the system of record so they are never stale. Model training still reads the synthetic 3,000-row history, because there are no real past runs to train on yet.
- The S3 store is tested against a mocked S3 (moto) in the suite, and end to end in `docker compose --profile full` against SeaweedFS. MinIO stopped publishing free images in 2025, so the compose file uses SeaweedFS; any S3-compatible store works. That run found a real problem: SeaweedFS returned server-side-encrypted files still encrypted. So encryption by the store is now a setting (`VO_S3_SSE`, on by default for AWS), and every read is checked against the file's content hash. The CI workflow runs the suite on both databases on every push, and inside the Docker image.
- The LLM answer cache moved from a JSON file to the `extraction_cache` table: a key is written once (the first answer wins), so several runs or servers saving at once can't wipe each other's answers. An old cache file, or the recorded sample answers the Docker image seeds, is imported once without replacing anything. Keys carry a hash of the reading prompt, so a changed prompt reads documents afresh.
**Date:** 2026-11-29
**Deciders:** Yatin (owner)

## Context

Everything lives in one SQLite file today (`db.py`: runs, events, documents, vendors, outbox, audit, shadow_runs), plus PDFs and ELA images on disk and a JSON extraction cache. That is right for a demo: one file, nothing to install. It won't hold up for a real procurement team, because the data comes in different shapes with different needs:

| Data | Shape | What it needs most |
|---|---|---|
| Runs, check rows, decisions, vendors, outbox | Related records, updated in transactions | Correctness: a run and its checks change together or not at all; many reviewers at once |
| Live events (the run view's stream) | Short-lived messages | Push to the browser now; kept only for replay |
| Audit trail | Append-only log | Can't be edited or deleted; kept for years |
| Uploaded PDFs, ELA images | Large files | Cheap, durable, encrypted, deleted on schedule |
| Tax registry, sanctions list | Reference lists, refreshed from outside | **The version used for each decision**, so a decision can be replayed later |
| Vendor master search | Lookups: exact (bank account, tax ID) and fuzzy (name) | Fast duplicate detection |
| Extraction cache | Key → reading | Quick lookup by file hash + reader |
| Dashboard and model training | Scans over all history | Aggregations that don't slow down live runs |
| Model cards and weights | Small versioned files | Reviewed like code |

## Decision

Use **few stores, each one earning its place.** Postgres is the system of record. Files go to object storage. Analytics run on DuckDB. Model cards stay in git. All access goes through a small `store` interface, so the demo keeps running on SQLite with no setup.

```
                 ┌──────────────────────── Postgres (system of record) ───────────────────────┐
 API / pipeline ─► runs, checks, vendors, outbox         one transaction per stage            │
                 │ events  ── LISTEN/NOTIFY ──► SSE      no separate message broker          │
                 │ audit   append-only, hash-chained, UPDATE/DELETE revoked                   │
                 │ registry_snapshots(source, as_of)     each run records the snapshot it used│
                 │ vendor search: unique index on bank key + tax ID, pg_trgm on names        │
                 │ extraction_cache(sha256, reader) → JSONB                                   │
                 └────────────────────────────────────────────────────────────────────────────┘
 uploads, ELA ──► Object storage (S3 / MinIO; local folder in dev), named by sha256,
                  encrypted, lifecycle rule deletes after retention period
 nightly export ─► Parquet ──► DuckDB: dashboard history, drift, model retraining
 model cards ───► git (backend/models), as today
```

What each choice buys:
- **Postgres** for the records: real transactions, row locks so two reviewers can't approve the same run, JSONB for check rows and readings (the same shape as today's JSON columns), `pg_trgm` for "is this a renamed existing vendor?" searches, and LISTEN/NOTIFY so the live run view gets pushed events without Redis or Kafka.
- **Audit as a hash chain** in its own table: each row stores the hash of the previous one, and the app's database user can only insert. Editing history breaks the chain, and a check finds it. Export it to write-once storage (S3 Object Lock) for the years-long keep.
- **Registry snapshots:** sanctions lists change. The decision "not on the sanctions list" is only meaningful together with *which* list. Each run stores the snapshot id, so any old decision can be re-checked exactly.
- **Object storage** for files: databases are a poor place for 10 MB PDFs. Content addressing (sha256) deduplicates resubmissions for free and matches the existing cache key.
- **DuckDB over Parquet** for analytics: the dashboard's history charts, PSI drift and retraining read all past runs. Doing that against the live database would compete with running pipelines. DuckDB is a single library, no server.

## Options considered

### Option A: Stay on SQLite for everything
| Dimension | Assessment |
|---|---|
| Complexity | Lowest |
| Cost | Free |
| Scalability | One writer at a time; one machine; files on local disk |
| Team familiarity | High |

**Pros:** zero setup, perfect for the case-study demo.
**Cons:** no concurrent reviewers, no tamper-proof audit, file storage tied to one disk. **Keep it as the dev/demo store, not production.**

### Option B: Postgres + object storage + DuckDB (chosen)
| Dimension | Assessment |
|---|---|
| Complexity | Medium: one database server, one bucket, one library |
| Cost | A small managed Postgres plus storage. Low |
| Scalability | Comfortably thousands of onboardings a day; read replica if the dashboard grows |
| Team familiarity | High: the schema barely changes from SQLite |

**Pros:** each kind of data gets what it needs with only two moving parts to run.
**Cons:** a migration step, and a nightly export job to look after.

### Option C: A specialist database for every use case
Mongo for documents, Redis for events and cache, Kafka for the stream, Elasticsearch for vendor search, a vector database for similar documents, a ledger database for audit.
| Dimension | Assessment |
|---|---|
| Complexity | High: six systems to run, secure, back up and keep in step |
| Cost | High |
| Scalability | Far beyond what onboarding needs (hundreds, not millions, a day) |
| Team familiarity | Mixed |

**Pros:** each part is best-in-class on paper.
**Cons:** a run's check rows, events and audit would live in different systems with no shared transaction. That makes "the decision and its reasons always match" hard to guarantee, which is the property this product sells. **Rejected.** Each would be added only when a measured limit forces it: Redis if NOTIFY can't keep up, OpenSearch if name search outgrows `pg_trgm`.

## Trade-off analysis

The main tension is **"right tool for each job" against "one transaction for the decision."** A run's checks, its decision, its vendor-master row, its outbox email and its audit line must commit together. Otherwise a crash could leave a vendor approved with no audit record, or an email sent for a decision that was rolled back. Keeping all of those in one Postgres database gives that for free. Only data that doesn't take part in the decision moves out: file bytes, analytics copies, model files. Files are written *before* the transaction, and referenced by hash inside it, so a failure leaves at worst an orphan file that cleanup removes.

## Consequences

- Easier: several reviewers at once; a provable audit trail; replaying any old decision against the registry it used; a dashboard that stays fast as history grows.
- Easier: the extraction cache becomes shared across servers, which helps ADR-0002 (local readings cached too).
- Harder: local development needs either SQLite (default) or `docker compose up postgres minio`.
- Harder: two SQL dialects behind the `store` interface. Keep queries plain, and run the test suite against both in CI.
- Revisit: at about 1M runs, partition `events` by month. If vendor search must cover the whole ERP, move it to a search engine.

## Action items

1. [ ] Add `app/store/` with one interface (runs, checks, vendors, outbox, audit, events, cache, registry) and two implementations: `sqlite` (today's code moved over) and `postgres`. Select with `VO_DB_URL`.
2. [ ] Add `app/files.py`: `put(bytes) -> sha256`, `get(sha256)`, with local-folder and S3 backends. Move uploads and ELA images to it.
3. [ ] Audit hash chain (`prev_hash`, `hash`) plus a `verify_audit()` check and test. In Postgres, grant INSERT only on `audit`.
4. [ ] `registry_snapshots` table; each run stores the snapshot id it was checked against; test that replaying an old run uses the old list.
5. [ ] Replace the SSE polling loop with LISTEN/NOTIFY on Postgres (keep polling on SQLite).
6. [ ] `scripts/export_parquet.py` plus DuckDB queries for the dashboard history, drift and training. `train_models.py` reads Parquet.
7. [ ] `docker-compose.yml` with Postgres and MinIO; CI runs the tests on both stores.
