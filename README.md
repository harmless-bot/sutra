# SUTRA

[![CI](https://github.com/harmless-bot/sutra/actions/workflows/ci.yml/badge.svg)](https://github.com/harmless-bot/sutra/actions/workflows/ci.yml)
[![License: Apache 2.0](https://img.shields.io/badge/License-Apache_2.0-blue.svg)](LICENSE)
[![Python 3.12](https://img.shields.io/badge/python-3.12-blue.svg)](https://www.python.org/downloads/)

**Unified digital-footprint analytics for Indian cybercrime investigation.**
Telecom CDR/IPDR, bank statements and social media activity, correlated into one
case and rendered as court-admissible output.

Built for **Problem Statement 6**, Chandigarh Police Hackathon 2026 — Team
**SignalX**, Chandigarh University.

---

## What problem this solves

Indian cyber-fraud investigation does not have a data problem. It has a
**correlation problem**.

The call records, the bank statement and the Telegram screenshot all exist. They
just exist in three different formats, on three different desks, and an officer
carrying thirty to sixty live complaints has to reconcile them by hand. The
single most important fact in a digital-arrest case — that a 47-minute call ended
at 10:04 and ₹12,50,000 left the victim's account at 10:07 — requires someone to
hold two documents and *notice*. In practice, nobody notices in time.

By the time a manual cross-reference is finished, the money has moved through
four layers and left the banking system.

**SUTRA ingests the messy files an officer already has a legal right to, and
returns a single defensible account of who did what, to whom, with which device,
using whose account, at what minute.**

| | Manual baseline | SUTRA |
|---|---|---|
| Which accounts received the money, and where did it go next? | 3–7 days | seconds |
| Which handset and SIMs were used, and when were they swapped? | 2–5 days | seconds |
| Has this account appeared in any other case? | rarely answered at all | instant |
| Minute-level sequence of call → login → transfer → post | rarely answered at all | seconds |
| Section 63 BSA exhibit pack | 2–4 days | one command |

On the bundled 22,000-record case, the full pipeline — hash, parse, resolve,
score — completes in **under one second**.

---

## Important: what this is, and what the data is

**This is defensive law-enforcement tooling.** It detects fraud; it does not
enable it. The repository discusses burner-phone signatures, mule-account
layering and SIM-box clusters — every one of those is a *detection heuristic*,
the pattern an investigator looks for after a crime is reported. There is no code
here to open accounts, move money, obtain SIMs, or contact victims. The output is
an investigative dossier for an officer who already holds a complaint.

**All data in this repository is synthetic.** No real CDR, IPDR, bank statement
or social media record is present, and none will be added. Real records cannot
lawfully be used outside a live investigation, and no operator or bank supplies
them to a hackathon team. Identifiers are drawn from reserved, non-routable
ranges:

| Identifier | Reservation |
|---|---|
| MSISDN | `+91 9000x xxxxx` — a block used only here |
| IMSI | MCC `001` — the ITU test network, never live |
| IMEI | TAC prefix `99` — unallocated by GSMA (Luhn check digit still valid) |
| IFSC | `SYNB0…` — not an allocated bank code |

The synthetic corpus is *authored* to contain a crime narrative that the pipeline
must **discover**. The analysis is genuine; only the input is manufactured.

---

## Quick start

Requires Python 3.12 (pinned — 3.14 lacks wheels for parts of the data stack) and
[`uv`](https://docs.astral.sh/uv/).

```bash
uv sync --extra dev
.venv/bin/sutra generate     # build the synthetic evidence bundle
.venv/bin/sutra ingest       # hash, parse, resolve, score
.venv/bin/sutra serve        # console at http://127.0.0.1:8848
```

No database server. No Docker. No npm build. One process serves the API and the
dashboard.

### Every command

| Command | What it does |
|---|---|
| `sutra generate` | Writes nine deliberately heterogeneous evidence files |
| `sutra ingest` | Hashes on receipt, auto-detects format, parses, analyses |
| `sutra alerts` | The ranked alert queue an officer sees |
| `sutra explain <id>` | Why one entity scored what it did, with source references |
| `sutra timeline --date 2026-08-14` | The minute-level cross-domain sequence |
| `sutra export` | Section 63 BSA exhibit pack as a PDF |
| `sutra manifest` | The Part A hash schedule |
| `sutra rules` | The rule library as officer-readable cards |
| `sutra serve` | Dashboard + JSON API |

---

## How it works

```
evidence files
     │
     ▼
[ vault ]      SHA-256 computed on the bytes as received, BEFORE parsing.
     │         Append-only. This is what Section 63 BSA requires and the
     │         entire basis of admissibility.
     ▼
[ parsers ]    Format auto-detected by header fingerprint, columns located by
     │         alias — never by position, so an operator reordering a column
     │         is a non-event rather than silent corruption.
     ▼
[ normalise ]  MSISDNs to E.164, amounts from Indian digit grouping, every
     │         timestamp to timezone-aware UTC. Without this the same person
     │         appears as five entities and link analysis fragments.
     ▼
[ enrich ]     Transfers paired by UTR across statements, rebuilding the
     │         counterparty graph that no single statement states outright.
     ▼
[ resolve ]    Account ↔ registered mobile ↔ IMEI ↔ handle collapsed into
     │         identities, each carrying a confidence tier.
     ▼
[ rules ]      26-rule library across telecom, financial and OSINT domains.
     │         Cross-domain hits weigh more than same-domain hits.
     ▼
[ output ]     Ranked alerts · timeline · money flow · network graph ·
               Section 63 exhibit pack
```

### The three constraints that shape everything

1. **Hash before parse.** A hash computed after transformation proves nothing. The
   vault computes SHA-256 on receipt, copies, then verifies the copy against the
   original digest before anything else touches the file.

2. **Lead ≠ evidence.** Every link carries a tier — `confirmed` (exact match on a
   unique identifier), `corroborated` (backed by ≥2 independent domains), or
   `inferred` (probabilistic). An identity is only as strong as its *weakest*
   link, and inferred identities are excluded from court-facing exports by
   default. This is the feature most likely to make a prosecutor trust the tool.

3. **No score without reasons.** Every score expands into the ordered rules that
   produced it, each linking to a source file and row. A score an officer cannot
   interrogate is a score they learn to ignore.

The rule library also refuses to ship an unexplainable rule: `Rule` cannot be
subclassed without supplying a trigger, why criminals do it, the innocent
explanation and its guard, required corroboration, and a recommended action.
Miss one and the import fails.

---

## Detection

Full library with thresholds and false-positive guards: **[docs/fraud-rules.md](docs/fraud-rules.md)**

**Telecom** — burner signature, IMEI/IMSI churn, SIM-box clustering, impossible
travel, voice-silent/data-loud (the only way to evidence an OTT call at all),
co-travel, cold-call fan-out, foreign-shift rhythm, tower-of-first-use.

**Financial** — dormant→hyperactive, pass-through ratio, fan-in/fan-out,
threshold structuring, cash-out concentration, shared provenance, layer depth and
money half-life, beneficiary recycling, commission back-flow, off-ramp signature.

**Social/OSINT** — broadcast-to-transaction coupling, handle churn, coordinated
posting, mule recruitment, identity bridges, template fingerprinting, time-zone
leakage.

Two of these deserve special mention:

- **FIN-08 beneficiary recycling** finds the same mule account across unrelated
  complaints in different states. This is *structurally impossible* under manual,
  jurisdiction-bounded investigation, and is the clearest demonstration of why a
  unified platform exists.
- **FIN-09 commission back-flow** separates a knowing participant from a genuine
  identity-theft victim — it protects innocent account holders as much as it
  convicts guilty ones. The interface says "account used as a conduit", never
  "suspect".

### False-positive governance

The bundled corpus contains **600 ordinary subscribers and 60 salaried accounts
mixed into the same evidence files as the criminals**, and two tests fail if any
rule fires on them. A corpus containing only criminals is the easy way to fake a
demo; that door is deliberately shut.

Beyond that: structural whitelists (salary, merchant, aggregator accounts),
minimum-corroboration thresholds for rules with common innocent explanations, and
officer feedback as a first-class input.

---

## What the platform will not claim

- **A device is not a person.** Devices are shared, stolen and planted. The
  platform reports device behaviour; attribution to a human being is an
  investigative conclusion.
- **A tower ping is not a location.** It is a coverage sector. Rendered as an
  area with a stated confidence, never a precise pin — because a precise pin will
  be cross-examined as one.
- **An account holder is not a criminal.** A large share of first-layer mules are
  vulnerable people who were recruited or coerced.

---

## Testing

```bash
uv run pytest -q     # 24 tests
```

These are regression tests for **detection**, not just code paths. The generator
plants a specific crime narrative; if a refactor stops the engine rediscovering
it, the tests fail. They also assert the policy invariants: no finding without
evidence, no score without reasons, non-standalone rules cannot alert alone,
every rule documents all five parts.

---

## Known limitations

Stated plainly, because a tool that hides its limits is not usable in court.

- **Broker detection by graph centrality does not work.** It reliably surfaces
  the money hub and structural connectors, but does not isolate the planted
  coordinator — they rank around 30th. The mule phones have alternative paths
  through the background call mesh, so the broker is not a genuine cut vertex.
  Ten approaches were tried and documented. What *does* find them is **TEL-06
  co-travel**, which notices they repeatedly share cell coverage with a mule
  holder while never calling them.
- **12 of the 26 documented rules are not yet implemented.** The framework is
  additive: subclass `Rule`, decorate with `@register`, nothing else changes.
- **No access control or action logging.** Single-user by design for the
  prototype.
- **Part B of the Section 63 certificate is not generated**, deliberately. It is a
  human expert's declaration; software that signed it would be producing a false
  certificate. The generated PDF says so on its face.
- **PDF ingestion uses the text layer, not OCR.** Genuinely scanned statements
  need an OCR stage that is not built.

---

## Repository layout

```
src/sutra/
  schema.py       canonical record types; every record carries provenance
  ingest/         vault (hashing), parsers, normalisation, UTR enrichment
  rules/          rule framework, context, engine, and the three rule modules
  entities.py     entity resolution — identifiers into identities
  graph.py        relationship graph, paths, clusters, money flow
  report.py       Section 63 exhibit pack
  api.py          FastAPI: JSON API + dashboard host
  static/         the single-page console
  synth/          the authored crime narrative and its ugly exporters
  memory.py       cross-session agent memory (local Ollama, optional)
docs/fraud-rules.md   the detection library
AGENTS.md             canonical context for AI agents working on this repo
```

---

## Licence

Apache-2.0. See [LICENSE](LICENSE).
