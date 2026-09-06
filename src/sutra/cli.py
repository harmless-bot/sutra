"""SUTRA command line.

    sutra serve               run the dashboard at http://127.0.0.1:8848
    sutra generate            build the synthetic evidence bundle
    sutra ingest              hash, parse and analyse data/evidence
    sutra alerts              the ranked alert queue an officer sees
    sutra explain <entity>    why a specific entity scored what it did
    sutra timeline            the minute-level cross-domain sequence
    sutra export              the Section 63 BSA exhibit pack as a PDF
    sutra manifest            the Section 63 BSA Part A hash schedule
    sutra rules               the rule library as officer-readable cards

Kept deliberately thin: every command is a few lines over the same library the
API and UI use, so nothing can be demonstrable on the CLI but broken elsewhere.
"""

from __future__ import annotations

import argparse
import sys
import textwrap
from datetime import timedelta
from pathlib import Path

from sutra.case import Case, load_case
from sutra.ingest.vault import EvidenceVault
from sutra.rules.engine import rule_catalogue

EVIDENCE = Path("data/evidence")
VAULT = Path("data/vault")
IST = timedelta(hours=5, minutes=30)

BOLD, DIM, RESET = "\033[1m", "\033[2m", "\033[0m"


def _rule(char: str = "─", width: int = 78) -> str:
    return char * width


def _ist(dt) -> str:
    return (dt + IST).strftime("%d %b %Y %H:%M:%S")


def _load() -> Case:
    if not EVIDENCE.exists():
        sys.exit("No evidence found. Run: sutra generate")
    return load_case("CHD-2026-0417", EVIDENCE, VAULT)


# --- commands --------------------------------------------------------------


def cmd_generate(args) -> None:
    from sutra.synth.exporters import export_corpus
    from sutra.synth.narrative import NarrativeBuilder

    builder = NarrativeBuilder()
    corpus = builder.build()
    written = export_corpus(corpus, EVIDENCE, builder)
    print(f"{BOLD}Synthetic evidence bundle{RESET}  →  {EVIDENCE}/")
    for path in written.values():
        print(f"  {path.stat().st_size / 1024:>8.1f} KB  {path.name}")
    counts = corpus.counts()
    print(f"\n{DIM}corpus: " + ", ".join(f"{v:,} {k}" for k, v in counts.items()) + RESET)
    print(f"{DIM}All identifiers are synthetic and non-routable. See AGENTS.md.{RESET}")


def cmd_ingest(args) -> None:
    case = _load()
    print(f"{BOLD}Ingested{RESET}")
    print(_rule())
    print(f"{'file':<44}{'parser':<24}{'rows':>8}")
    print(_rule())
    for row in case.evidence_manifest():
        print(f"{row['filename'][:43]:<44}{row['parser']!s:<24}{row['rows_parsed']:>8,}")
    print(_rule())
    summary = case.ctx.summary()
    print("  " + ", ".join(f"{v:,} {k}" for k, v in summary.items()))
    fired = case.assessment.summary()
    print(f"\n{BOLD}Analysis{RESET}: {fired['findings']} findings across "
          f"{len(fired['rules_fired'])} rules → {fired['entities_alertable']} alertable entities")


def cmd_alerts(args) -> None:
    case = _load()
    print(f"{BOLD}RANKED ALERT QUEUE{RESET}  ·  case CHD-2026-0417")
    print(_rule("═"))
    for i, entry in enumerate(case.assessment.ranked(limit=args.limit), 1):
        domains = "+".join(sorted(d.value for d in entry.domains))
        print(f"\n{BOLD}[{i}] {entry.score:>5}{RESET}  {entry.entity_kind}="
              f"{entry.entity}  {DIM}{domains} · {entry.best_confidence.value}{RESET}")
        print(f"     {DIM}rules: {', '.join(sorted(set(entry.rule_ids)))}{RESET}")
        for finding in sorted(entry.findings, key=lambda f: -f.weight)[:args.reasons]:
            body = textwrap.fill(finding.headline, 70,
                                 initial_indent="     • ", subsequent_indent="       ")
            print(body)


def cmd_explain(args) -> None:
    case = _load()
    entry = case.assessment.entities.get(args.entity)
    if entry is None:
        sys.exit(f"No findings for {args.entity}")
    print(f"{BOLD}{entry.entity_kind} {entry.entity}{RESET}   score {entry.score}"
          f"   {entry.best_confidence.value}")
    print(_rule("═"))
    for finding in sorted(entry.findings, key=lambda f: -f.weight):
        print(f"\n{BOLD}{finding.rule_id}  {finding.rule_name}{RESET}"
              f"   {DIM}weight {finding.weight} · {finding.confidence.value}{RESET}")
        print(textwrap.fill(finding.headline, 74, initial_indent="  ",
                            subsequent_indent="  "))
        print(f"  {DIM}evidence:{RESET}")
        for ev in finding.evidence:
            src = f"  [{ev.source_id}" + (f":{ev.row_ref}]" if ev.row_ref else "]")
            print(textwrap.fill(f"- {ev.description}{DIM}{src}{RESET}", 74,
                                initial_indent="    ", subsequent_indent="      "))


def cmd_timeline(args) -> None:
    """The money shot: the minute-level cross-domain sequence."""
    case = _load()
    events: list[tuple] = []
    for s in case.ctx.sessions:
        if s.app_hint == "messaging-video" and s.duration_s > 2400:
            events.append((s.end, "TELECOM", f"{s.duration_s // 60}-min encrypted "
                                             f"video session ends ({s.msisdn})"))
        elif s.app_hint == "net-banking":
            events.append((s.start, "TELECOM", f"net-banking login ({s.msisdn})"))
    flagged = set(case.assessment.entities)
    for t in case.ctx.transactions:
        if t.account in flagged and t.amount >= 100_000:
            events.append((t.posted_at, "MONEY",
                           f"{t.direction} Rs {t.amount:,.0f}  a/c {t.account}"))
    for e in case.ctx.social:
        if e.event_type == "broadcast":
            events.append((e.occurred_at, "SOCIAL", f'{e.channel}: "{e.text}"'))

    events.sort(key=lambda x: x[0])
    if args.date:
        events = [e for e in events if str((e[0] + IST).date()) == args.date]

    print(f"{BOLD}CROSS-DOMAIN TIMELINE{RESET}  {DIM}(times in IST){RESET}")
    print(_rule("═"))
    colour = {"TELECOM": "\033[34m", "MONEY": "\033[32m", "SOCIAL": "\033[35m"}
    for when, lane, text in events[:args.limit]:
        print(f"{_ist(when)}  {colour[lane]}{lane:<8}{RESET}  {text}")


def cmd_manifest(args) -> None:
    case = Case(case_id="CHD-2026-0417", vault=EvidenceVault(VAULT))
    rows = case.evidence_manifest()
    if not rows:
        sys.exit("Vault is empty. Run: sutra ingest")
    print(f"{BOLD}SECTION 63 BSA 2023 — PART A SCHEDULE{RESET}")
    print(f"{DIM}Hash captured on receipt, before parsing. "
          f"'verified' re-computes it now.{RESET}")
    print(_rule("═"))
    for row in rows:
        mark = "OK" if row["verified"] else "MISMATCH"
        print(f"\n{row['filename']}")
        print(f"  SHA-256   {row['sha256']}")
        print(f"  received  {row['received_at']}   size {row['size_bytes']:,} bytes")
        print(f"  re-verify {mark}")


def cmd_export(args) -> None:
    from sutra.report import build_exhibit_pack

    case = _load()
    out = Path(args.out)
    build_exhibit_pack(case, out, include_leads=args.include_leads)
    print(f"{BOLD}Exhibit pack{RESET}  →  {out}  "
          f"({out.stat().st_size / 1024:.0f} KB)")
    print(f"{DIM}Section 63 BSA 2023 Part A schedule + findings annexure. "
          f"Part B remains an unsigned declaration for a competent person.{RESET}")


def cmd_serve(args) -> None:
    import uvicorn
    print(f"{BOLD}SUTRA console{RESET}  →  http://{args.host}:{args.port}")
    uvicorn.run("sutra.api:app", host=args.host, port=args.port, log_level="warning")


def cmd_rules(args) -> None:
    print(f"{BOLD}SUTRA RULE LIBRARY{RESET}")
    print(_rule("═"))
    for card in rule_catalogue():
        flag = "" if card["standalone"] == "True" else f"  {DIM}[composite only]{RESET}"
        print(f"\n{BOLD}{card['id']}  {card['name']}{RESET}  {DIM}{card['domain']}{RESET}{flag}")
        for label in ("trigger", "why", "innocent_explanation", "corroboration", "action"):
            print(textwrap.fill(f"{label.replace('_', ' ')}: {card[label]}", 74,
                                initial_indent="    ", subsequent_indent="      "))


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="sutra", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("generate", help="build the synthetic evidence bundle").set_defaults(fn=cmd_generate)
    sub.add_parser("ingest", help="hash, parse and analyse").set_defaults(fn=cmd_ingest)

    p = sub.add_parser("alerts", help="ranked alert queue")
    p.add_argument("--limit", type=int, default=8)
    p.add_argument("--reasons", type=int, default=3)
    p.set_defaults(fn=cmd_alerts)

    p = sub.add_parser("explain", help="why an entity scored what it did")
    p.add_argument("entity")
    p.set_defaults(fn=cmd_explain)

    p = sub.add_parser("timeline", help="minute-level cross-domain sequence")
    p.add_argument("--date", help="filter to one IST date, e.g. 2026-08-14")
    p.add_argument("--limit", type=int, default=40)
    p.set_defaults(fn=cmd_timeline)

    p = sub.add_parser("export", help="generate the Section 63 exhibit pack")
    p.add_argument("--out", default="exhibit_pack.pdf")
    p.add_argument("--include-leads", action="store_true",
                   help="also schedule entities resting on inferred links (off by default)")
    p.set_defaults(fn=cmd_export)

    p = sub.add_parser("serve", help="run the dashboard and API")
    p.add_argument("--port", type=int, default=8848)
    p.add_argument("--host", default="127.0.0.1")
    p.set_defaults(fn=cmd_serve)

    sub.add_parser("manifest", help="Section 63 BSA hash schedule").set_defaults(fn=cmd_manifest)
    sub.add_parser("rules", help="the rule library").set_defaults(fn=cmd_rules)

    args = parser.parse_args(argv)
    args.fn(args)


if __name__ == "__main__":
    main()
