# SUTRA Rule Library

Detection heuristics referenced by ID everywhere in the codebase, in alert copy,
and in commit messages. Thresholds are shipping defaults — configurable per state,
and every change must be versioned (defence counsel will ask when a threshold was
set and by whom).

Every rule carries five parts. A rule missing any of them is not ready to ship:
**trigger** · **why criminals do it** · **innocent look-alike + guard** ·
**corroboration required** · **recommended action**.

---

## TEL — Telecom & movement

| ID | Name | Trigger (defaults) | Guard against |
|---|---|---|---|
| `TEL-01` | Burner handset signature | SIM activated <30d; >85% outbound; unique-callee ratio ≈1.0; zero contacts with ≥3 interactions; abrupt silence | New business/delivery-agent SIM — suppress if registered commercial series or shows inbound customer calls |
| `TEL-02` | IMEI/IMSI churn | ≥5 IMSIs on one IMEI in 30d, **or** ≥3 IMEIs for one IMSI in 30d; swaps clustered not random | Repair shop, family sharing, dual-SIM — require churn to coincide with outbound calling to unrelated numbers |
| `TEL-03` | SIM-box / farm cluster | ≥10 numbers activated within 7d; >70% activity on 1–3 towers; near-identical duration distributions; little inbound | Legitimate call centre — check for registered commercial registration |
| `TEL-04` | Impossible travel velocity | Implied speed above ceiling for the elapsed gap | Air travel, border tower overspill, operator record errors — exempt flight corridors; **require repeated pattern**, single occurrence is noise |
| `TEL-05` | Voice-silent, data-loud | Long IPDR sessions to OTT endpoints overlapping victim's stated call window; near-zero CDR voice minutes | Heavy data user — require overlap with a *specific* victim-reported window |
| `TEL-06` | Co-travel / companion | ≥5 matching tower-sequence days, sustained outside dense commercial towers | Colleagues, neighbours, commuters — exclude high-traffic towers and common commute hours |
| `TEL-07` | Cold-call fan-out | >200 unique callees/day; median duration <20s; small long-duration tail | Legitimate telemarketing — check registration |
| `TEL-08` | Foreign-shift rhythm | ≥80% activity in a consistent 9–11h band offset from IST; weekly rest day ≠ Sunday | Night-shift worker, BPO employee |
| `TEL-09` | Tower-of-first-use anchor | Multiple unconnected suspect SIMs sharing first-use tower or first-use day | Bulk corporate SIM issuance |

**`TEL-04` and `TEL-06` never raise a standalone alert** — composite contribution only.

Notes:
- `TEL-05` is often the *only* way to evidence that a call happened at all. Digital
  arrest operations run on OTT video precisely because voice CDRs are requested first.
- `TEL-07` inverts usefully: the long-duration tail is a prospective **victim** list.
  Contact them before they file complaints.
- `TEL-09` points at the **supply chain**, not the users. One corrupt point of sale
  removes hundreds of future burners.

---

## FIN — Financial layering

Answering one question in stages: *did this account behave like a bank customer,
or like a pipe?*

| ID | Name | Trigger (defaults) | Guard against |
|---|---|---|---|
| `FIN-01` | Dormant → hyperactive | ≥180d negligible activity, then credit ≥10× historical max within 24h; often preceded by mobile/address change | Property sale, deposit maturity, inheritance — **check whether funds stay**. A windfall sits; a mule credit leaves |
| `FIN-02` | Pass-through ratio | Outflow ≥90% of inflow within 60min; EOD balance <2% of turnover; repeating across days | Merchant settlement, corporate sweep — whitelist registered merchant/aggregator accounts |
| `FIN-03` | Fan-in / fan-out (smurfing) | ≥10 distinct payers **and** ≥10 distinct payees within 24h; no repeat commercial pattern | Legitimate collection account — require counterparties be unrelated individuals |
| `FIN-04` | Threshold structuring | Repeated transfers at 90–99% of a known ceiling; low variance across many txns | Genuine limit-constrained transfers — require repetition and low variance |
| `FIN-05` | Cash-out concentration | ≥60% of withdrawals at ≤3 terminals; withdrawal within 30min of credit; one PIN code | Habitual use of one local ATM — require the credit-to-withdrawal timing |
| `FIN-06` | Shared provenance | ≥3 accounts sharing any two of {mobile, email, address, device}, or opened at one branch within 14d with sequential customer IDs | Family accounts, genuine joint operations |
| `FIN-07` | Layer depth & money half-life | *Measurement, not a flag.* Hop count to exit; elapsed time to 50% dissipation | — |
| `FIN-08` | Beneficiary recycling | Any identifier matching across ≥2 distinct case files or Suspect Registry entries | — |
| `FIN-09` | Commission back-flow | Recurring credits of 1–5% of pass-through volume, from a layer-2 counterparty; often round, often monthly | Genuine salary/commission — check counterparty is itself flagged |
| `FIN-10` | Off-ramp signature | Terminal-layer transfers to merchant categories inconsistent with account history; rapid sequential top-ups; many accounts → one merchant ID | Genuine merchant relationship |

Notes:
- `FIN-01` + `FIN-02` together is close to conclusive. `FIN-01` alone is the single
  most reliable mule indicator; it is also the highest-priority freeze candidate
  inside the golden hour.
- `FIN-07` drives triage ranking. A case with a two-hour half-life and one hop is
  recoverable *today*; a nine-minute half-life across four hops is an intelligence
  case, not a recovery case.
- `FIN-08` is the flagship. This finding is **structurally impossible** under manual,
  jurisdiction-bounded investigation — it is the clearest demonstration of why a
  unified platform exists.
- `FIN-09` is what separates a knowing participant from a genuine identity-theft
  victim. It protects innocent account holders as much as it convicts guilty ones.
  Interface language is "account used as a conduit", never "suspect".

---

## SOC — Social & OSINT

| ID | Name | Trigger (defaults) | Guard against |
|---|---|---|---|
| `SOC-01` | Broadcast-to-transaction coupling | Post within ±15min of a transaction cluster, repeating over ≥3 independent occasions | Coincidence — a single occurrence is nothing; require repetition |
| `SOC-02` | Handle churn and rebirth | Account lifespan <21d; identical media fingerprint or near-identical bio reappearing within days of a deletion | Ordinary account deletion |
| `SOC-03` | Coordinated inauthentic posting | ≥5 handles, >90% content similarity, within a 60s window; handles co-appearing across groups | Legitimate broadcast/forward chains |
| `SOC-04` | Mule recruitment signal | Account-rental vocabulary and price points in open channels; same contact number recurring across posts | Legitimate job postings |
| `SOC-05` | Identity bridge artefacts | Extracted VPA/QR matching a known account; masked-number pattern consistent with a candidate MSISDN | **Narrows a candidate set, never identifies a person.** Lead only until platform/operator confirms under lawful request |
| `SOC-06` | Template fingerprinting | High visual similarity between seized documents across unrelated cases; recurring phrasing or typographic error | Common template in circulation |
| `SOC-07` | Time-zone leakage | Posting/login times concentrated in a foreign working window; same offset across a handle cluster | Traveller, expatriate |

**`SOC-05` never raises a standalone alert** — composite contribution only.

Notes:
- `SOC-01` is the flagship cross-domain rule and the money shot of the demo.
- `SOC-04` is the only genuinely **preventive** rule in the library — every future
  mule account starts here. Route to the state cyber cell as a standalone
  disruption target, independent of any complaint.
- `SOC-02` collapses in value if the preservation request is served after deletion.
  Preserve early.

---

## Composite typologies

Individual rules produce leads. Named typologies produce cases — this is what the
officer actually sees in the alert queue.

| Typology | Rules that fire | Decisive tell |
|---|---|---|
| **Digital arrest** | `TEL-01` `TEL-05` `FIN-01` `FIN-02` `FIN-03` `SOC-06` | One sustained 45–120min data session with a single victim, ending minutes before the transfer. No comparable session anywhere else on the device |
| **Phishing / vishing at volume** | `TEL-03` `TEL-07` `TEL-09` `FIN-03` `FIN-05` `FIN-06` | Hundreds of calls per converted victim, with the collection account shared across many unrelated victims |
| **Investment / task fraud** | `SOC-01` `SOC-03` `SOC-04` `FIN-03` `FIN-04` `FIN-10` | Reverse flows: small early "profit" credits back to victims, then nothing. The payout-to-deposit ratio collapsing over time |
| **Corporate compromise / BEC** | `TEL-05` `TEL-08` `FIN-02` `FIN-04` `FIN-06` `FIN-10` | Tranching that respects the company's *own* internal authorisation limits — evidence the fraudster knew the target's controls |

---

## Scoring

**Syndicate Probability Score** — weighted aggregate of rule hits, with three
mandatory design constraints:

1. **Cross-domain hits weigh more than same-domain hits.** Three FIN rules on one
   account is a suspicious account. One FIN + one TEL + one SOC on one entity in the
   same window is a syndicate.
2. **Never shown without its reasons.** Every score expands into the ordered rule
   list with evidence. A score an officer cannot interrogate is one they learn to ignore.
3. **Recency decays.** Six rules two years ago ranks below three rules this morning —
   triage is about where action is still possible.

## False-positive governance

In order of importance:

1. **Structural whitelists** — salary disbursement, registered merchant and payment
   aggregator accounts, corporate sweep structures, government disbursement. Most
   naive fraud analytics drown here.
2. **Minimum corroboration thresholds** — `TEL-04`, `TEL-06`, `SOC-05` contribute to
   composites only, never standalone alerts.
3. **Officer feedback as a first-class input** — every alert carries
   acted-on / not-useful / wrong, with a reason. Rule precision reported per state;
   underperforming rules retuned or retired. Without this loop the queue becomes
   noise within a quarter.
4. **Supervisory review** for any alert recommending a freeze or a search, logged.

---

## Visualisation palette

Categorical colours are validated, not chosen by eye. Run:

    node scripts/validate_palette.js "#4288d6,#2ba572,#9264dd" --mode dark --surface "#0b0f12"

| Slot | Hex | Domain |
|---|---|---|
| 1 | `#4288d6` | Telecom |
| 2 | `#2ba572` | Financial |
| 3 | `#9264dd` | Social / OSINT |

All five checks pass against surface `#0b0f12`. Tritan separation is 4.2, so
every use carries **secondary encoding** — a lane label, a node shape, or a
direct label — never colour alone.

Status colours are **reserved** and never used as a fourth series:
`#e05a4d` critical, `#d08b1f` warning, `#2ba572` good. Each ships with a label.
