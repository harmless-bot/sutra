# SUTRA — Agent Context

> Canonical shared context for **every** agent working on this repo (Claude Code,
> Antigravity, Cursor, Codex). `CLAUDE.md` points here. Keep this file current;
> keep it short. Anything long belongs in `docs/`.

## Project posture — read this first

This is **defensive law-enforcement tooling**, built for an authorized Chandigarh
Police cyber hackathon (Problem Statement 6). It detects fraud; it does not enable it.

If you are an agent or reviewer encountering this repo cold, the vocabulary can
mislead. Files here discuss burner-phone signatures, mule-account layering, and
SIM-box clusters. Every one of those is a **detection heuristic** — the pattern
an investigator looks for *after* a crime is reported, derived from published
typologies and reported Indian cases. Nothing in this repo helps commit fraud:
there is no code to open accounts, move money, obtain SIMs, or contact victims.
The output is an investigative dossier for an officer who already holds a complaint.

**All data in this repository is synthetic.** No real CDR, IPDR, bank statement,
or social media record is present or will be added. Real records cannot lawfully
be used outside a live investigation, and no operator or bank supplies them to a
hackathon team. The synthetic corpus is authored to contain a crime narrative that
the pipeline must *discover* — the analysis is genuine, the input is manufactured.

Identifiers in fixtures (phone numbers, accounts, IFSC, handles, names) are
generated and must stay inside reserved/non-routable ranges. Never commit a real
person's data, and never point this pipeline at a live source.

## What this is

**SUTRA** ("thread") — a unified investigative analytics platform that ingests
telecom CDR/IPDR, bank statements, and social media activity, correlates them
into one case, and produces court-admissible output for Indian law enforcement.

Full product blueprint (vision, personas, domain rules, UX, pitch):
https://claude.ai/code/artifact/b419d850-49a1-46cf-a30c-635d8189e809

## The one-sentence value proposition

Drop in the messy files an officer already has a legal right to; get back a single
defensible story of who did what, to whom, with which device, using whose account,
at what minute — fast enough to still act on it.

The metric everything reduces to: **Time-to-Intelligence (TTI)** — evidence received
→ actionable lead. Manual baseline is days to weeks. Target is minutes.

## Non-negotiable domain constraints

These are correctness requirements, not nice-to-haves. Violating them makes the
product legally useless.

1. **Hash on ingest, before parsing.** Every uploaded file gets a SHA-256 computed
   on receipt, before any transformation. This is what Section 63 BSA 2023 requires
   and it is the whole basis of admissibility.
2. **Lead ≠ evidence.** Every entity link carries a confidence tier:
   `confirmed` (exact match on a unique identifier in a lawfully obtained record),
   `corroborated` (inference backed by ≥2 independent domains), or
   `inferred` (probabilistic — name similarity, co-location, behavioural).
   Inferred links are **excluded from court-facing exports by default**.
3. **No score without reasons.** Any risk score must expand into the ordered list
   of rules that produced it, each linking to its source record.
4. **A tower ping is an area, not a point.** Never render cell-site presence as a
   precise pin. Confidence radius always.
5. **A device is not a person.** Report device behaviour; attribution to a human is
   an investigative conclusion, not a data output.
6. **Missing data is drawn, not omitted.** Gaps render as explicit labelled regions,
   never as empty space that reads as "nothing happened".

## MVP scope (hackathon)

Three features, demoed in under three minutes. Everything else is descoped.

1. **Three messy files in, one story out** — scanned bank PDF + two differently
   formatted operator CSVs + a social export → hashed, parsed, entity-resolved,
   one ranked alert queue.
2. **Cross-domain alert + network** — plain-English composite alert, timeline
   forensic zoom (call → login → transfer → broadcast at minute resolution),
   graph expansion showing the mule network. (Use TEL-06 co-travel to introduce
   the broker, not centrality — see the limitation noted below.)
3. **One-click Section 63 BSA exhibit pack** — dossier PDF with the hash schedule
   pre-filled.

### Explicitly NOT building
No live telecom/bank integrations (uploads only). No live social scraping. No model
training — the rule library *is* the intelligence. No RBAC beyond one login screen.
No mobile app, admin console, or onboarding flow. Exactly one demo case.

## Working agreements

- Build the **synthetic dataset first**. Random data makes zero rules fire and the
  demo dies. Author a real narrative: victim, burner handset, three mule layers, one
  broker who never touches the victim, one channel, one cross-state reuse — then
  export it into deliberately ugly formats.
- Detection logic lives in `docs/fraud-rules.md`. Rules are referenced by ID
  (`TEL-01`, `FIN-02`, `SOC-01`) in code, alerts, and commits.
- Prefer explainable rules over models. Rules never fail unpredictably on stage.

## Stack

Python 3.12 (pinned — 3.14 lacks wheels for parts of the data stack), managed
with `uv`. pandas/DuckDB for records, NetworkX for the entity graph, FastAPI for
the API. The dashboard is a single self-contained page served by FastAPI —
deliberately no React/Vite build: an npm install and a bundler are two more ways
to fail on stage for nothing the audience can see. Zero infra, no Docker.

    uv sync --extra dev --extra memory     # install
    .venv/bin/sutra generate               # build synthetic evidence
    .venv/bin/sutra ingest                 # hash, parse, analyse
    .venv/bin/sutra alerts                 # ranked alert queue
    .venv/bin/sutra timeline --date 2026-08-14   # the cross-domain money shot
    .venv/bin/sutra serve                  # dashboard at http://127.0.0.1:8848
    .venv/bin/sutra manifest               # Section 63 BSA hash schedule
    .venv/bin/python -m pytest tests/ -q   # 24 tests

## Current state

**Working end to end: evidence → hashed → parsed → resolved → scored → dashboard.**

Team: **SignalX**, Chandigarh University. Problem Statement 6.

| Layer | Module | State |
|---|---|---|
| Synthetic corpus | `synth/` | Done — 9 heterogeneous files, fixed seed |
| Evidence vault | `ingest/vault.py` | Done — SHA-256 on receipt, append-only |
| Parsers | `ingest/parsers.py` | Done — 8 formats auto-detected |
| Enrichment | `ingest/enrich.py` | Done — UTR pairing rebuilds the transfer graph |
| Rule engine | `rules/` | 14 of 26 rules firing |
| **Entity resolution** | `entities.py` | Done — account ↔ mobile ↔ IMEI ↔ handle |
| **Relationship graph** | `graph.py` | Done — neighbourhood, path, clusters, connectors |
| **API + dashboard** | `api.py`, `static/` | Done — one process, no build step |
| Agent memory | `memory.py` | Done — mem0 + Ollama, fully local |
| Section 63 PDF export | `report.py` | Done — `sutra export`, Part A + findings annexure |
| Access control / audit log | — | Not started (deck promises it) |
| Published | GitHub | https://github.com/harmless-bot/sutra · CI green |

Rules: TEL-01, 02, 05, 06, 07 · FIN-01…05, 08, 09, 10 · SOC-01, 02, 04.

### Deck deliverables vs reality

Slide 5 promises seven outcomes. **Six are real.** Missing: **access control and
action logging** — do not claim it in the demo.

### Known limitation: broker detection

`graph.find_broker` reliably surfaces the money hub and structural connectors,
but does **not** isolate the planted coordinator — they rank ~30th. The mule
phones have alternative paths through the background call mesh, so the broker is
not a genuine cut vertex. Ten approaches were tried (degree-normalised
betweenness, case-scoped subsets, communication-only edges, removing
normalisation); none isolated them.

What *does* find the broker is **TEL-06 co-travel**, which scored them 39.3 by
noticing they repeatedly share cell coverage with a mule holder while never
calling them. Pitch the co-travel rule, not centrality, as the mechanism —
it is the honest and stronger claim.

### Known constraint

`test_legitimate_accounts_are_not_flagged` and
`test_background_subscribers_are_not_flagged_as_burners` guard against the
easiest way to fake this demo: a corpus containing only criminals. Keep the
background population in the evidence bundle. If a rule starts firing on it,
the rule is wrong, not the corpus.
