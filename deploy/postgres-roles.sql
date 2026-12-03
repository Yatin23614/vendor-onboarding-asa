-- The app's own login (ADR-0003). Run as the owner after `python -m scripts.migrate`.
-- The app may read and write the records, but the audit trail is insert-only and registry
-- snapshots can't be changed once recorded. The append-only trigger also stops the owner.
DO $$ BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'vo_app') THEN
    CREATE ROLE vo_app LOGIN PASSWORD 'change-me';
  END IF;
END $$;
GRANT USAGE ON SCHEMA public TO vo_app;
GRANT SELECT, INSERT, UPDATE ON runs, documents, vendors TO vo_app;
GRANT SELECT, INSERT, UPDATE ON users TO vo_app;
GRANT SELECT, INSERT, UPDATE ON bank_changes TO vo_app;  -- requests move through statuses; never deleted
GRANT SELECT, INSERT, UPDATE, DELETE ON drafts TO vo_app;  -- saved, replaced, deleted on send and after 30 days
GRANT SELECT, INSERT, UPDATE, DELETE ON verifications TO vo_app;  -- verifier cache: upserted; old rows pruned
GRANT SELECT, INSERT ON reminders TO vo_app;  -- one row per reminder email queued; never changed
GRANT SELECT, INSERT, UPDATE, DELETE ON sessions TO vo_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON password_resets, password_reset_limits TO vo_app;
GRANT SELECT, INSERT, UPDATE ON login_events TO vo_app;  -- a sign-in is recorded as a failure, then marked ok
GRANT SELECT, INSERT, DELETE ON signup_attempts, signups_made TO vo_app;  -- sign-up limits; old rows are pruned
GRANT SELECT, INSERT ON events, outbox, shadow_runs, registry_snapshots, audit, llm_calls, extraction_cache TO vo_app;
REVOKE UPDATE, DELETE, TRUNCATE ON audit, registry_snapshots FROM vo_app;
GRANT USAGE ON ALL SEQUENCES IN SCHEMA public TO vo_app;
