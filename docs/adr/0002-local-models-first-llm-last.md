# ADR-0002: Local models first, the LLM last

**Status:** Accepted (built 2026-11-29: 9 of 9 scenarios identical, 36 of 40 documents read without the LLM)
**Date:** 2026-11-29
**Deciders:** Yatin (owner)

Builds on ADR-0001 ("the LLM reads, rules decide", in the README's design decisions). That rule stays the same: no model, local or LLM, ever approves or rejects.

## Context

Today every document goes to the LLM first (`extract.py:_read`). Local readers only step in when the LLM is down:

```
now:   LLM ──fails──► label reader (text PDF) / Tesseract → label reader (scan)
```

What that costs us:
- **Speed and rate limits.** Free-tier Gemini allows a few calls a minute, so we have to warm the cache before every demo.
- **Cost at scale.** Every document is a paid call, even a clean text PDF whose fields sit next to plain labels.
- **Privacy.** Every bank letter and tax certificate leaves our machine.
- **Hallucination.** On the blurry Kaveri cheque, Gemini invented a company name and an IBAN. Local readers fail by returning nothing, not by inventing.

What makes local-first safe here: most fields we read can be checked without any model. Tax IDs and bank codes have check digits (`ids.py`). Names, numbers and dates can be compared with the vendor's form. Document type can be checked against title keywords. So we can tell when a local reading is trustworthy, instead of hoping it is.

The hard requirement: **local-first must not make any decision worse.** The same submission must never get a worse outcome than it would under LLM-first, in either direction: wrongly blocking a good vendor, or letting a bad one through.

## Decision

Read every document with a cascade of local readers, cheapest first. A reading is **accepted** only when independent evidence confirms it. Anything unconfirmed goes up to the next reader, with the LLM last. And **before any check fails because of something a local reader saw, the LLM gets a second look.**

```
          ┌─────────────────────────────────────────────────────────┐
document ─► 1 text layer + label reader  (text PDFs, ~ms, free)     │
          │ 2 local OCR: Tesseract → RapidOCR (scans, ~1 s, free)   │
          │ 3 LLM (vision for scans)          (seconds, metered)    │
          └─────────────────────────────────────────────────────────┘
   after each step: confirmation gate ── all confirmed? ── yes ─► use it
                                                       └── no ──► next step
```

**Confirmation gate.** A local reading is accepted only if every one of these is true:

| Field kind | Confirmed when |
|---|---|
| Tax ID (GSTIN), IFSC | Passes its check digit or format **and** equals the form value (IBAN, routing and sort code were removed by ADR-0009) |
| Company / holder name | `names.compare` says "same" with the form (exact after normalising, not "almost") |
| Account number, dates | Equals the form value / parses as a valid date |
| Document type | Title keywords give one clear type, matching what was declared |
| Every required field for that type | Present |
| Scan | Quality model says readable; OCR confidence ≥ 0.75 |

**Escalation rules.** These keep correctness the same:
1. **Disagreement goes to the LLM, never to a failure.** If a local reading differs from the form, that may be a misread, not fraud. Before the check runs, the document is read again by the LLM. A check fails only on what the LLM (or a confirmed local reading) saw. A local misread can never block a vendor.
2. **Agreement is never trusted without proof.** An unconfirmed match ("almost", a missing check digit, low OCR confidence) also goes up. A local reader can't accidentally pass a bad document either.
3. **The scan-quality veto applies to every reader.** If the image is unreadable, nothing read from it is used, whichever reader produced it (the Kaveri rule).
4. **The editing check (ELA) runs on every scan,** whoever read it. It works on the image, not the reading.
5. **LLM down:** we fall back to today's behaviour. Unconfirmed readings send the run to a reviewer, never a guess.

Every extraction records which reader produced it and why it was accepted or escalated. That shows up in the run view ("Read locally: GSTIN check digit and name matched the form") and in the audit trail.

**Proof before go-live (same rule as the models).** Add a shadow mode: for every sample and every live run, both paths run, local-first and LLM-first, and we compare the final decisions. Local-first becomes the default only when:
- all 9 sample scenarios give identical decisions and identical check rows under both paths (a new test in `test_scenarios.py`);
- in shadow on real traffic, decision agreement = 100% and field agreement ≥ 99% on accepted local readings, over at least 200 runs;
- any disagreement is reviewed by a person and turned into a test.

## Options considered

### Option A: Keep LLM first (today)
| Dimension | Assessment |
|---|---|
| Complexity | Low (it exists) |
| Cost | One metered call per document |
| Scalability | Bound by rate limits; needs cache warming |
| Team familiarity | High |

**Pros:** one reader for every layout; nothing to tune.
**Cons:** slow, metered, every document leaves the machine, invents values from bad images.

### Option B: Local first with a confirmation gate and LLM escalation (chosen)
| Dimension | Assessment |
|---|---|
| Complexity | Medium: a gate, an escalation path, a shadow comparison |
| Cost | LLM only for unconfirmed readings. Estimate: text PDFs almost never, clean scans rarely, messy scans and mismatches always |
| Scalability | Most documents need no network call |
| Team familiarity | High: every piece (label reader, OCR, validators, name matcher) already exists |

**Pros:** faster, cheaper, more private. The LLM's attention goes to the hard cases. Every decision is backed by evidence.
**Cons:** two paths to test; the gate has to be kept strict.

### Option C: Local only, no LLM
| Dimension | Assessment |
|---|---|
| Complexity | Low |
| Cost | Free |
| Scalability | High |
| Team familiarity | High |

**Pros:** fully offline.
**Cons:** loses the LLM's strengths: odd layouts, spotting that a "bank letter" is really an invoice, handwriting. More runs go to reviewers. **Worse correctness, so rejected.**

### Option D: Local and LLM always, then vote
**Pros:** the most signal.
**Cons:** full LLM cost and latency on every document, so none of the gain. Use it only as the shadow evaluation, not in production.

## Trade-off analysis

The real risk in local-first is a **confident local misread**. For example, OCR reads `0` as `O` in an account number, and that matches a typo on the form. The gate defends against this in three ways:
- **Check digits.** A misread rarely still passes a checksum (about 1 in 97 for IBAN, 1 in 36 for GSTIN).
- **Agreement with an independent source.** The form was typed by the vendor, the document was printed by the bank or government. For both to say the same wrong thing is unlikely, and when they do, the fault is in the documents themselves, which the LLM would read the same way.
- **The editing check.** It looks at the image, so a doctored document that agrees with the form (Copperfield) is caught whoever reads it.

The asymmetry we protect: a local reader may **skip** a decision (escalate), but may never **cause** a negative one.

## Consequences

- Easier: demos run without warming the cache. Most runs finish in under a second. A clear privacy story: "most documents are never sent to a third party."
- Easier: hallucinations drop, because the LLM is no longer asked about images the local readers already found unreadable.
- Harder: the extraction result needs `reader`, `confirmed_by` and `escalated_because` fields, and the run view must show them.
- Harder: every new field must declare how it is confirmed. Without a rule it always escalates, which is safe but costly.
- Revisit: once there are 200+ real runs in shadow, check how often each document type escalates. Above about 30% for a type, improve that reader (better labels, OCR tuning).

## Action items

1. [ ] `extract.py`: split `_read` into `read_local(path, type)` → reading + confidence, and `read_llm`. Add a `cascade()` that applies the gate.
2. [ ] Add `confirm.py`: the per-field confirmation rules (table above), using `ids.py` and `names.compare`. It takes the form as input.
3. [ ] Pipeline: run the gate after formats are known, then re-read with the LLM before any `fix`/`block` check that came from a local reading (rule 1).
4. [ ] Record `reader`, `confirmed_by` and `escalated_because` on each extraction. Show them in Run → Read documents.
5. [ ] Shadow comparison: `VO_READ_MODE=local_first|llm_first|both`. With `both`, store both decisions in `shadow_runs` and show agreement on the Models page.
6. [ ] Test: every scenario gives an identical decision under both modes. Plus a test where a deliberate OCR misread is escalated, not failed.
7. [ ] Update README, CLAUDE.md core rule and the demo script ("read locally / asked the LLM because …").
