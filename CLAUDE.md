# Vendor onboarding (case study PS-2)

Take-home case study for the AI Solutions Analyst role: an automated vendor onboarding process, from submission to approved / pending / rejected, with a live run view and a dashboard. Graded on: it actually runs, edge cases handled deliberately, UI quality, and clear explanations for a non-technical buyer. Explain things to the user in simple, easy English.

## Core rule

The LLM only reads documents into fields (and says what type a document really is). Every decision comes from the deterministic rules in `backend/app/checks.py` and `decide.py`. Never let model output pass or fail a check directly. When the LLM is unavailable, text PDFs use the label reader in `extract.py`; unreadable scans go to human review, never a guess.

The learned models (`app/scan.py`, `risk.py`, `person_names.py`, `timing.py`, cards in `backend/models/`) may flag, rank or send to a person; they never approve or reject. A model goes live only if it clears the bar in `scripts/train_models.py`. After changing sample data, retrain with `python -m scripts.train_models`.

## Working on it

- Backend: Python, FastAPI, SQLite (`backend/`). Tests: `cd backend && ../.venv/bin/python -m pytest -q` (runs with `VO_LLM=off`).
- Frontend: React + Vite (`frontend/`). `npm run build`; FastAPI serves `frontend/dist`. Check at 380px width.
- Sample data is generated: change `backend/scripts/make_samples.py`, then run `python -m scripts.make_samples` and `python -m scripts.warm_cache` from `backend/`.
- Every demo scenario has a test in `tests/test_scenarios.py`. A new rule needs a test, and a new scenario needs a test with its expected outcome.
- Vendor-facing text must never reveal why a fraud or sanctions check failed.
- All data is synthetic. Do not add real company names, tax IDs or bank details.
