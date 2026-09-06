"""HTTP API and dashboard host.

One process serves both the JSON API and the single-page dashboard. That is a
deliberate demo-robustness decision: a separate frontend build (npm install, a
bundler, a dev server on another port, CORS) is three additional ways to fail
in front of judges, in exchange for nothing the audience can see.

The case is analysed once at startup and held in memory. A hackathon demo does
not need multi-tenancy, and pretending otherwise would cost time better spent
on the analysis itself.
"""

from __future__ import annotations

from datetime import timedelta
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse, JSONResponse

from sutra.case import Case, load_case
from sutra.graph import (
    build_graph,
    communities,
    find_broker,
    graph_stats,
    money_flow,
    neighbourhood,
    shortest_path,
)
from sutra.rules.engine import rule_catalogue

EVIDENCE = Path("data/evidence")
VAULT = Path("data/vault")
STATIC = Path(__file__).parent / "static"
IST = timedelta(hours=5, minutes=30)

app = FastAPI(title="SUTRA", docs_url="/api/docs")

_state: dict[str, Any] = {}


def _case() -> Case:
    if "case" not in _state:
        if not EVIDENCE.exists():
            raise HTTPException(503, "No evidence. Run: sutra generate")
        case = load_case("CHD-2026-0417", EVIDENCE, VAULT)
        _state["case"] = case
        _state["graph"] = build_graph(case.ctx, case.assessment, case.identities)
    return _state["case"]


def _graph():
    _case()
    return _state["graph"]


def _ist(dt) -> str:
    return (dt + IST).strftime("%Y-%m-%d %H:%M:%S")


# --- overview --------------------------------------------------------------


@app.get("/api/overview")
def overview() -> dict:
    case = _case()
    summary = case.assessment.summary()
    ranked = case.assessment.ranked(limit=200)
    manifest = case.evidence_manifest()
    return {
        "case_id": case.case_id,
        "records": case.ctx.summary(),
        "findings": summary["findings"],
        "rules_fired": summary["rules_fired"],
        "per_rule": summary["per_rule"],
        "alertable": summary["entities_alertable"],
        "identities": len(case.identities),
        "graph": graph_stats(_graph()),
        "evidence": manifest,
        "evidence_verified": all(row["verified"] for row in manifest),
        "top_score": ranked[0].score if ranked else 0,
    }


@app.get("/api/alerts")
def alerts(limit: int = Query(25, ge=1, le=200)) -> list[dict]:
    case = _case()
    out = []
    for entry in case.assessment.ranked(limit=limit):
        identity = entry.identity
        out.append({
            "entity": entry.entity,
            "label": entry.label or entry.entity,
            "kind": entry.entity_kind,
            "score": entry.score,
            "confidence": entry.best_confidence.value,
            "domains": sorted(d.value for d in entry.domains),
            "rules": sorted(set(entry.rule_ids)),
            "court_safe": getattr(identity, "court_safe", True),
            "findings": [
                {
                    "rule_id": f.rule_id,
                    "rule_name": f.rule_name,
                    "headline": f.headline,
                    "confidence": f.confidence.value,
                    "weight": f.weight,
                    "domain": f.domain.value,
                    "evidence": [
                        {"description": e.description, "source_id": e.source_id,
                         "row_ref": e.row_ref}
                        for e in f.evidence
                    ],
                }
                for f in sorted(entry.findings, key=lambda f: -f.weight)
            ],
        })
    return out


@app.get("/api/identity/{identity_id:path}")
def identity(identity_id: str) -> dict:
    case = _case()
    for ident in case.identities:
        if ident.identity_id == identity_id:
            return ident.summary()
    raise HTTPException(404, "identity not found")


@app.get("/api/timeline")
def timeline(date: str | None = None, limit: int = Query(200, ge=1, le=2000)) -> list[dict]:
    """Cross-domain events on one axis — the product's core claim."""
    case = _case()
    flagged = {f.entity for f in case.assessment.findings}
    events: list[dict] = []

    for s in case.ctx.sessions:
        if s.app_hint == "messaging-video" and s.duration_s > 2400:
            events.append({"at": s.end, "lane": "telecom", "kind": "ott_call_end",
                           "text": f"{s.duration_s // 60}-minute encrypted video "
                                   f"session ends", "entity": s.msisdn,
                           "source_id": s.source_id, "row_ref": s.row_ref})
        elif s.app_hint == "net-banking":
            events.append({"at": s.start, "lane": "telecom", "kind": "login",
                           "text": "net-banking login", "entity": s.msisdn,
                           "source_id": s.source_id, "row_ref": s.row_ref})

    for t in case.ctx.transactions:
        if t.account in flagged and t.amount >= 50_000:
            events.append({"at": t.posted_at, "lane": "financial",
                           "kind": t.direction,
                           "text": f"{t.direction} Rs {t.amount:,.0f} ({t.channel})",
                           "entity": t.account, "amount": t.amount,
                           "source_id": t.source_id, "row_ref": t.row_ref})

    for e in case.ctx.social:
        if e.event_type in ("broadcast", "post"):
            events.append({"at": e.occurred_at, "lane": "social", "kind": e.event_type,
                           "text": f'{e.channel or e.handle}: "{e.text[:70]}"',
                           "entity": e.handle, "source_id": e.source_id,
                           "row_ref": e.row_ref})

    events.sort(key=lambda x: x["at"])
    if date:
        events = [e for e in events if str((e["at"] + IST).date()) == date]
    return [{**e, "at": _ist(e["at"]), "iso": e["at"].isoformat()} for e in events[:limit]]


# --- graph -----------------------------------------------------------------


def _resolve_node(node: str) -> str:
    """Accept either a raw identifier or a prefixed identity key.

    Alerts are keyed by identity ("account:98873024520", "msisdn:+9199..."),
    but graph nodes are raw identifiers. Rather than make every caller strip the
    prefix correctly — and a "+" in a query string decodes to a space if it is
    not percent-encoded — the server accepts both forms.
    """
    g = _graph()
    if node in g:
        return node
    if ":" in node:
        stripped = node.split(":", 1)[1]
        if stripped in g:
            return stripped
    # A "+" that arrived as a space (unencoded query string).
    if node.startswith(" "):
        candidate = "+" + node[1:]
        if candidate in g:
            return candidate
    return node


@app.get("/api/graph/neighbourhood")
def graph_neighbourhood(node: str, hops: int = Query(1, ge=1, le=3),
                        limit: int = Query(60, ge=5, le=300)) -> dict:
    return neighbourhood(_graph(), _resolve_node(node), hops=hops,
                         limit=limit).to_dict()


@app.get("/api/graph/path")
def graph_path(a: str, b: str) -> dict:
    return shortest_path(_graph(), _resolve_node(a), _resolve_node(b)).to_dict()


@app.get("/api/graph/brokers")
def graph_brokers(top: int = Query(5, ge=1, le=25)) -> list[dict]:
    return find_broker(_graph(), top=top)


@app.get("/api/flow")
def flow() -> dict:
    """Layered money movement — the 'where did it go' view."""
    return money_flow(_graph(), _case().ctx)


@app.get("/api/graph/communities")
def graph_communities() -> list[dict]:
    return communities(_graph())


# --- reference -------------------------------------------------------------


@app.get("/api/rules")
def rules() -> list[dict]:
    return rule_catalogue()


@app.get("/api/manifest")
def manifest() -> dict:
    case = _case()
    rows = case.evidence_manifest()
    return {
        "case_id": case.case_id,
        "statute": "Section 63, Bharatiya Sakshya Adhiniyam 2023 — Part A schedule",
        "algorithm": "SHA-256",
        "note": ("Hash computed on the bytes as received, before any parsing or "
                 "transformation. 'verified' re-computes it now — the operation a "
                 "court performs against the seized original."),
        "records": rows,
        "all_verified": all(r["verified"] for r in rows),
    }


@app.get("/api/search")
def search(q: str = Query(..., min_length=3)) -> list[dict]:
    """One field, any identifier — number, account, IMEI, handle, holder name."""
    case = _case()
    needle = q.strip().lower()
    hits: list[dict] = []
    seen: set[str] = set()

    def add(value: str, kind: str, detail: str) -> None:
        if value in seen:
            return
        seen.add(value)
        entry = case.assessment.entities.get(value)
        hits.append({"value": value, "kind": kind, "detail": detail,
                     "score": entry.score if entry else 0.0})

    for account in case.ctx.accounts:
        if needle in account.lower():
            profile = case.ctx.profile_by_account.get(account)
            add(account, "account", profile.holder_name if profile else "account")
    for profile in case.ctx.profiles:
        if needle in profile.holder_name.lower():
            add(profile.account, "account", profile.holder_name)
    for number in case.ctx.calls_by_number:
        if needle in number:
            add(number, "msisdn", "mobile number")
    for imei in case.ctx.imsis_by_imei:
        if needle in imei:
            add(imei, "imei", "handset")
    for handle in case.ctx.social_by_handle:
        if needle in handle.lower():
            add(handle, "handle", "social handle")
    return sorted(hits, key=lambda h: -h["score"])[:40]


# --- dashboard -------------------------------------------------------------


@app.get("/api/export")
def export() -> FileResponse:
    """Generate and return the Section 63 exhibit pack."""
    from sutra.report import build_exhibit_pack

    out = Path("exhibit_pack.pdf")
    build_exhibit_pack(_case(), out)
    return FileResponse(out, media_type="application/pdf", filename=out.name)


@app.get("/")
def index() -> FileResponse:
    return FileResponse(STATIC / "index.html")


@app.get("/health")
def health() -> JSONResponse:
    return JSONResponse({"ok": True})
