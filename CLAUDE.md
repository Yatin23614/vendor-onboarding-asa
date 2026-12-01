# Vendor onboarding (case study PS-2)

Take-home case study for the AI Solutions Analyst role: an automated vendor onboarding process, from submission to approved / pending / rejected, with a live run view and a dashboard. Graded on: it actually runs, edge cases handled deliberately, UI quality, and clear explanations for a non-technical buyer. Explain things to the user in simple, easy English.

## Core rule

Readers only turn documents into fields (and say what type a document really is). Every decision comes from the deterministic rules in `backend/app/checks.py` and `decide.py`. Never let model output pass or fail a check directly.

Local readers go first, the LLM last (ADR-0002, `docs/adr/`). A local reading is used only when `app/confirm.py` backs every value up (check digits, the form, the title, image quality); anything that would fail or flag a check is re-read by the LLM first. A new field needs a confirmation rule there. After changing readers or samples, run `python -m scripts.compare_read_modes`: local-first stays the default only while every scenario gives identical decisions. When the LLM is unavailable, the local reading is used as a fallback; unreadable scans go to human review, never a guess.

The reading prompt (`extract.SYSTEM`) has a test set in `backend/evals/extract/`. Before changing the prompt, run `python -m scripts.eval_extract run --prompt new.txt`, then `compare var/evals/new.json`: it must not lose a document that the baseline reads right, nor guess more on unreadable pages. The cache key includes a hash of the prompt, so a shipped change re-reads documents by itself; re-record `tests/fixtures/llm_answers.json` (`python -m scripts.warm_cache`, then `python -m scripts.record_answers`) and run `run --save-baseline`. Every LLM call is recorded in `llm_calls` and shown on the Models page (`/api/llm`). After changing samples, run `eval_extract build` and the baseline again.

The learned models (`app/scan.py`, `risk.py`, `person_names.py`, `timing.py`, cards in `backend/models/`) may flag, rank or send to a person; they never approve or reject. A model goes live only if it clears the bar in `scripts/train_models.py`. After changing sample data, retrain with `python -m scripts.train_models`.

## Working on it

- Docker: `docker compose up --build` (SQLite) or `--profile full` (Postgres + S3). The image is Ubuntu 24.04 (Python 3.12), so keep code 3.12-compatible.
- Backend: Python, FastAPI (`backend/`). Tests: `cd backend && ../.venv/bin/python -m pytest -q` (runs with `VO_LLM=off`).
- Storage (ADR-0003): SQLite by default, Postgres with `VO_DB_URL`; files via `app/files.py` (local or S3 with `VO_FILES_URL`). Write SQL in SQLite style through `db.conn().execute`; `db.to_postgres` translates it. Writes that belong to one decision go inside `db.transaction()`. Never UPDATE or DELETE `audit`. New SQL must pass the suite on both stores: run it once more with `VO_DB_URL` set to a local Postgres.
- Frontend: React + Vite (`frontend/`). `npm run build`; FastAPI serves `frontend/dist`. Check at 380px width.
- UI (ADR-0004): glass (`.glass`) only on controls: top bar, phone tab bar, stage rail, progress pill. Never on content (checks, tables, verdict) and never glass on glass. Colours are tokens in `index.css` with a dark set; run `python3 frontend/scripts/contrast.py` after changing them, and `node frontend/scripts/screenshots.cjs` to look at light, dark, more-contrast and phone.
- Sample data is generated: change `backend/scripts/make_samples.py`, then run `python -m scripts.make_samples`, `python -m scripts.warm_cache` and `python -m scripts.record_answers` from `backend/`. LLM answers are cached in the database (`extraction_cache`), keyed by document, model and prompt.
- Every demo scenario has a test in `tests/test_scenarios.py`. A new rule needs a test, and a new scenario needs a test with its expected outcome.
- Every new route needs `require_role` (or `current_user`) and a test in `tests/test_permissions.py`. Role checks happen on the server only; the UI hides what a role can't use, it does not guard it.
- Pip (vendor helper, ADR-0006): it advises only and never decides. Its only RAG source is `backend/help/*.md`, never stored runs or other vendors. Banned words (`BANNED` in `app/pet/guard.py`: sanction, fraud, registry, risk score, model, and so on) must never reach a vendor. Before changing `answer.SYSTEM` or the help pages, run `python -m scripts.eval_pet retrieval` (hit rate must stay at or above 0.85), then `eval_pet answers` and `eval_pet compare var/evals/pet_answers.json`: no case that passes in the baseline may fail. Pip's two networks (`pet_intent_router`, `pet_problem_spotter`) go live only if they clear the bar in `scripts/train_models.py`; retrain with `python -m scripts.train_models`.
- Outside checks (ADR-0007, `app/verify/`): verifiers only return facts (confirmed, not_found, unknown). Their rows are passed, review or skipped and never block or ask the vendor for anything. Tests never call real services: use `VO_VERIFIERS=fake` or `off`; only `-m live` tests do, and only with `VO_LIVE_TESTS=1`. The Companies House key is a network secret added by the proxy (HTTP Basic, key as user name, empty password); never put a key in code. A bank change needs two different staff members and the old bank stays in use until it is applied. Run `python -m scripts.send_reminders` daily.
- Vendor-facing text must never reveal why a fraud or sanctions check failed.
- All data is synthetic. Do not add real company names, tax IDs or bank details.
