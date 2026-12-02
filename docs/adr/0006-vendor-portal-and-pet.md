# ADR-0006: Vendor sign-up, a vendor portal, and the helper pet (Pip)

**Status:** Accepted (built 2026-12-01)
**Date:** 2026-12-01
**Deciders:** Yatin (owner)

## Context

Only procurement staff could enter a vendor, and they had to type the vendor's details for them. Vendors know their own details best. Vendors also get stuck: a wrong digit or a missing document sends a submission back for corrections, and that costs days.

We want vendors to sign up, enter their own company, and get help while they fill the form, before they send it. The help must never weaken the core rule: readers read, **rules decide**.

Constraints:
- No new dependency and no new service. The case study must still run with one command.
- Same answer every time for the same question, as far as possible. The help must also work when the LLM is down.
- The pet must not leak how fraud and sanctions checks work.

## Decision

**A new `vendor` role, outside the staff ladder.** Vendors sign up themselves (`VO_VENDOR_SIGNUP`, on by default; `0` turns it off). Staff accounts are still made only by an admin. A vendor sees only their own submissions, and only what the vendor-facing messages already say. Another vendor's submission answers 404, not 403, so its existence is not shown. Each vendor can have 3 in progress and 10 per day, and uploads have a size limit (413).

**A step-by-step portal.** Company, Tax, Bank, Contact and spend, Documents, Check and send. The vendor also gets a list of their submissions and a status page. When a correction is asked for, they send the fix from the portal. After sending, the same deterministic rules decide, as for staff.

**Pip advises only.** Pip never approves, rejects or decides. It never says why a fraud or sanctions check failed, and never mentions risk scores or registry look-ups. It reads only what this vendor typed and the help pages. Its only browser storage is a "minimised" flag.

**Two small neural networks, in plain Python.** Both are small multi-layer networks (`app/ml/mlp.py`) with no new package. It is the same pattern as the logistic model already in the project: train in `scripts/train_models.py`, write a card in `backend/models/`, and go live only if the card clears its bar.
- **Question router** (`pet_intent_router`): which help page a question is about, or "other" (which is refused). Bar: held-out accuracy at least 0.85 and macro-F1 at least 0.80. **Live**: blind held-out accuracy 0.900, macro-F1 0.898.
- **Problem spotter** (`pet_problem_spotter`): the chance that a step will need a correction. Bar: held-out AUC at least 0.85 on every step, and not more than 0.01 below a logistic baseline. **Shadow**: it did not clear its bar honestly (worst step, "tax", AUC 0.403 against 0.554 for the baseline). So it is not used. Pip warns from simple form rules only. We chose to ship an honest "shadow" card over lowering the bar.

**RAG with BM25, not embeddings.** Pip answers from the app's own help pages (`backend/help/*.md`), split at `## ` headings. Search is BM25 (k1 1.5, b 0.75), top 3 passages, with a score floor of 1.0. Below the floor, Pip says it does not know and makes no LLM call. The LLM (Gemini, through an OpenAI-compatible client) sees only those passages and must answer in plain text, at most 80 words, naming its sources. Before the call, a refusal guard sends off-topic, other-company, "why did my check fail" and prompt-trick questions to a fixed refusal. After the call, an output guard blocks banned words and claims about decisions. With the LLM off, Pip shows the best passage and its source.

**Accepted risk: sign-up shows that an email is registered.** A duplicate email answers 409 "An account with this email already exists. Sign in instead." That tells a stranger the email has an account. We accept it, because a vague answer would leave a real vendor confused, and because sign-up is limited to 5 attempts per IP per hour (429). Sign-in itself still gives the same answer for a wrong password and an unknown email (ADR-0005).

## Options considered

### Option A: Keep vendors out; staff type everything
**Cons:** slow, error-prone, and staff become typists. **Not chosen.**

### Option B: Embeddings and a vector database for the help search
**Pros:** finds paraphrases better.
**Cons:** a new service or package, a model to download, and results that change when the model changes. The help set is seven short pages. BM25 is small, exact, and the same every time. **Not chosen.** If the help grows to hundreds of pages, revisit.

### Option C: Let the LLM answer freely
**Cons:** it could invent policy, or explain how checks work. **Rejected.** The LLM only rewrites passages it is given.

### Option D: A neural-network library (PyTorch, scikit-learn MLP)
**Cons:** a heavy new dependency for networks with a few thousand weights. **Not chosen.** Plain Python is enough and easy to read.

### Option E: Let Pip's spotter block sending
**Cons:** a model would pass or fail a submission. That breaks the core rule. **Rejected.** Warnings are advice; rules decide.

### Option F: Hide whether an email exists at sign-up
**Pros:** no leak.
**Cons:** needs email verification, which is out of scope here. **Left for later.**

## Consequences

- Easier: vendors fix problems before sending, so fewer corrections come back.
- Easier to trust: Pip's answers always name a help section, and the same question gets the same passage.
- Harder: the help pages are now part of the product. Changing them or `answer.SYSTEM` needs the eval in `CLAUDE.md`.
- Honest limit: both networks are trained on small, made-up data, so their scores say little about real vendors' wording.
- Every vendor route needs `require_vendor` and a test in `tests/test_permissions.py`.
- Out of scope: email verification, invitations, password reset by email, editing a submission after sending, and a spoken Pip.

Superseded in part: ADR-0005 said "No vendor logins". That no longer holds.

Extended by ADR-0008: the Documents step now gives a quick, advisory check of each file as it is attached (local readers only, nothing stored), and the vendor can ask for a person to look at a document. Pip and its help pages are unchanged.
