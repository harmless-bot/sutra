"""Entity relationship graph and the analyses an investigator actually runs.

Slide 4 of the pitch calls this the "Live Entity Relationship Network Graph".
What makes it useful rather than decorative is that it answers named questions:

    find_broker()      who controls flow without touching the victim?
    shortest_path()    how are these two connected?
    communities()      which accounts move money as a bloc?
    expand()           show me one more hop, not the whole hairball

AGENTS.md is explicit that a full-network dump is a design failure — officers
get a hairball that conveys complexity and communicates nothing. Every function
here therefore returns a *bounded* subgraph, and `expand` is the only way to
widen it.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import networkx as nx

from sutra.entities import Identity
from sutra.rules.context import RuleContext
from sutra.rules.engine import Assessment

# Edge kinds, and how heavily each counts when measuring influence.
EDGE_WEIGHTS = {"transfer": 1.0, "call": 0.6, "device": 0.9, "identity": 1.0}


@dataclass
class GraphView:
    """A bounded slice of the network, ready for the UI."""

    nodes: list[dict] = field(default_factory=list)
    edges: list[dict] = field(default_factory=list)
    note: str = ""

    def to_dict(self) -> dict:
        return {"nodes": self.nodes, "edges": self.edges, "note": self.note}


def build_graph(ctx: RuleContext, assessment: Assessment,
                identities: list[Identity]) -> nx.MultiDiGraph:
    """Assemble the full graph. Callers should slice it, not render it whole."""
    g = nx.MultiDiGraph()

    scores: dict[str, float] = {}
    for entry in assessment.entities.values():
        for finding in entry.findings:
            scores[finding.entity] = max(scores.get(finding.entity, 0.0), entry.score)

    # Propagate each score across its resolved identity. Financial rules attach
    # findings to an account and telecom rules to a number, but entity
    # resolution has already established that a mule's account and the mobile
    # registered against it are one actor. Without this, that person's phone
    # looks unflagged, and any analysis seeded from "flagged entities" cannot
    # see the connections running through it.
    for identity in identities:
        peak = max((scores.get(v, 0.0) for v in identity.all_ids()), default=0.0)
        if peak <= 0:
            continue
        for value in identity.all_ids():
            scores[value] = max(scores.get(value, 0.0), peak)

    def add(node: str, kind: str, **attrs) -> None:
        if node not in g:
            g.add_node(node, kind=kind, score=scores.get(node, 0.0), **attrs)

    # Accounts, named from KYC where we have it.
    for account in ctx.accounts:
        profile = ctx.profile_by_account.get(account)
        add(account, "account",
            label=profile.holder_name if profile else account,
            account=account)

    # Money movement. Parallel transfers collapse into one weighted edge.
    flows: dict[tuple[str, str], dict] = {}
    for t in ctx.transactions:
        if t.direction != "debit" or not t.counterparty_account:
            continue
        key = (t.account, t.counterparty_account)
        agg = flows.setdefault(key, {"amount": 0.0, "count": 0, "first": t.posted_at,
                                     "source_id": t.source_id, "row_ref": t.row_ref})
        agg["amount"] += t.amount
        agg["count"] += 1
        agg["first"] = min(agg["first"], t.posted_at)
    for (src, dst), agg in flows.items():
        add(src, "account", label=src, account=src)
        add(dst, "account", label=dst, account=dst)
        g.add_edge(src, dst, kind="transfer", amount=agg["amount"],
                   count=agg["count"], at=agg["first"].isoformat(),
                   source_id=agg["source_id"], row_ref=agg["row_ref"])

    # Telecom contact, limited to numbers that actually recur — a single call
    # to a stranger is noise, not a relationship.
    contact: dict[tuple[str, str], int] = {}
    for c in ctx.calls:
        contact[(c.caller, c.callee)] = contact.get((c.caller, c.callee), 0) + 1
    for (a, b), n in contact.items():
        if n < 3 and scores.get(a, 0) == 0 and scores.get(b, 0) == 0:
            continue
        add(a, "msisdn", label=a)
        add(b, "msisdn", label=b)
        g.add_edge(a, b, kind="call", count=n)

    # Devices bind numbers together — this is often the only visible link
    # between two people who never call each other.
    for imei, numbers in ctx.numbers_by_imei.items():
        if len(numbers) < 2:
            continue
        add(imei, "imei", label=f"IMEI {imei[-6:]}")
        for number in numbers:
            add(number, "msisdn", label=number)
            g.add_edge(number, imei, kind="device")

    # Identity edges: the joins entity resolution established.
    for identity in identities:
        for link in identity.links:
            left = link.left.split(":", 1)[1]
            right = link.right.split(":", 1)[1]
            if left in g and right in g:
                g.add_edge(left, right, kind="identity",
                           confidence=link.confidence.value, basis=link.basis,
                           source_id=link.source_id)
    return g


def _undirected(g: nx.MultiDiGraph) -> nx.Graph:
    """Weighted simple graph for centrality and path finding."""
    h = nx.Graph()
    for u, v, data in g.edges(data=True):
        w = EDGE_WEIGHTS.get(data.get("kind"), 0.5)
        if h.has_edge(u, v):
            h[u][v]["weight"] += w
        else:
            h.add_edge(u, v, weight=w)
    return h


def _node_payload(g: nx.MultiDiGraph, node: str) -> dict:
    data = g.nodes[node]
    return {"id": node, "kind": data.get("kind", "unknown"),
            "label": data.get("label", node), "score": round(data.get("score", 0.0), 1),
            "degree": g.degree(node)}


def _edge_payload(u: str, v: str, data: dict) -> dict:
    return {"source": u, "target": v, "kind": data.get("kind", "link"),
            "amount": data.get("amount"), "count": data.get("count"),
            "confidence": data.get("confidence"), "basis": data.get("basis"),
            "source_id": data.get("source_id")}


def neighbourhood(g: nx.MultiDiGraph, node: str, hops: int = 1,
                  limit: int = 60) -> GraphView:
    """The progressive-disclosure primitive: one node plus `hops` of context."""
    if node not in g:
        return GraphView(note=f"{node} is not in the graph")
    def interest(n: str) -> tuple:
        """Rank a candidate neighbour by how much it can teach an investigator.

        Selection is by importance at every hop, not only when the result
        overflows. Expanding a cold-calling burner returns hundreds of victims
        it dialled once; taking them in arbitrary order fills the canvas with
        leaf nodes and hides the two accounts that matter. Flagged entities
        come first, then structurally connected ones, then everything else.
        """
        data = g.nodes[n]
        kinds = {d.get("kind") for _, _, d in g.edges(n, data=True)}
        meaningful = bool(kinds & {"transfer", "identity", "device"})
        return (-data.get("score", 0.0), not meaningful, -g.degree(n))

    keep = {node}
    frontier = {node}
    for _ in range(hops):
        nxt: set[str] = set()
        for n in frontier:
            nxt |= set(g.successors(n)) | set(g.predecessors(n))
        nxt -= keep
        # Budget each hop so a single high-degree node cannot consume the view.
        budget = max(0, limit - len(keep))
        chosen = sorted(nxt, key=interest)[:budget]
        keep |= set(chosen)
        frontier = set(chosen)
        if len(keep) >= limit:
            break

    sub = g.subgraph(keep)
    return GraphView(
        nodes=[_node_payload(g, n) for n in sub.nodes],
        edges=[_edge_payload(u, v, d) for u, v, d in sub.edges(data=True)],
        note=f"{len(sub.nodes)} nodes within {hops} hop(s) of {node}",
    )


def shortest_path(g: nx.MultiDiGraph, a: str, b: str) -> GraphView:
    """'How are these two connected?' — the single most used control."""
    h = _undirected(g)
    if a not in h or b not in h:
        return GraphView(note="one or both entities are not in the graph")
    try:
        path = nx.shortest_path(h, a, b)
    except nx.NetworkXNoPath:
        return GraphView(note=f"no connection found between {a} and {b}")
    sub = g.subgraph(path)
    hops = len(path) - 1
    return GraphView(
        nodes=[_node_payload(g, n) for n in path],
        edges=[_edge_payload(u, v, d) for u, v, d in sub.edges(data=True)
               if u in path and v in path],
        note=f"connected through {hops} hop(s): " + " -> ".join(
            g.nodes[n].get("label", n) for n in path),
    )


def find_broker(g: nx.MultiDiGraph, seeds: set[str] | None = None,
                top: int = 5,
                edge_kinds: tuple[str, ...] = ("call", "device")
                ) -> list[dict]:
    """Who connects the flagged entities without being flagged themselves?

    Two design decisions matter here, and both were arrived at by watching the
    naive version fail on this corpus:

    1. **Scope to the case, not the world.** Global betweenness over a national
       graph surfaces whichever background subscriber happens to bridge two
       large call clusters. An investigator never asks "who is most central in
       India" — they ask "who connects the accounts and numbers in *my* case".
       So the analysis runs on the sub-network induced by the flagged entities
       and their immediate neighbours.

    2. **Rank by position, then report exposure.** An earlier version excluded
       any node that carried findings, on the theory that a broker hides. That
       filter removed the actual broker from its own results: TEL-06 co-travel
       had already flagged them, which is the rule working exactly as designed.
       Structural position is what identifies a controller; whether they also
       tripped a behavioural rule is context to report, not a qualification to
       impose.

    3. **Brokerage is a communication role, so money edges are excluded.**
       Including transfer edges makes the aggregator account win every time: 32
       mules pay into it, so it touches everything. But removing it disconnects
       nothing that was not already converging there. A coordinator is found in
       who *talks* to whom — which is why `edge_kinds` defaults to contact and
       device links. Use flow analysis to find the hub; use this to find the
       person holding the cells together.
    """
    if seeds is None:
        seeds = {n for n, d in g.nodes(data=True) if d.get("score", 0) > 0}
    seeds = {s for s in seeds if s in g}
    if len(seeds) < 2:
        return []

    # Induced neighbourhood: the flagged set plus one hop, which is where a
    # connector between two flagged cells necessarily lives.
    scope = set(seeds)
    for node in seeds:
        scope |= set(g.successors(node)) | set(g.predecessors(node))

    scoped = g.subgraph(scope)
    filtered = nx.MultiDiGraph()
    filtered.add_nodes_from(scoped.nodes(data=True))
    for u, v, data in scoped.edges(data=True):
        if data.get("kind") in edge_kinds:
            filtered.add_edge(u, v, **data)
    h = _undirected(filtered)
    h.remove_nodes_from([n for n in list(h.nodes) if h.degree(n) == 0])
    if h.number_of_nodes() < 3:
        return []

    # Betweenness measured only over paths that actually matter: those between
    # flagged entities.
    # Endpoints must exist in the *filtered* graph. Normalisation is off
    # deliberately: it divides by all possible seed pairs, but money edges have
    # been removed, so most account-to-account pairs are unreachable here. That
    # denominator crushed every real score toward zero and buried the broker at
    # rank 30 of 33. Raw path counts compare candidates on the same footing.
    endpoints = [n for n in seeds if n in h]
    if len(endpoints) < 2:
        return []
    centrality = nx.betweenness_centrality_subset(
        h, sources=endpoints, targets=endpoints, weight="weight", normalized=False)

    ranked = []
    for node, score in centrality.items():
        if score <= 0:
            continue
        # A coordinator is a person operating a handset, not a bank account.
        # Account nodes are hubs of money flow and belong to the separate
        # "where did the money pool" question.
        if g.nodes[node].get("kind") not in ("msisdn", "imei"):
            continue
        reach = len({n for n in h.neighbors(node) if n in seeds})
        if reach < 2:
            continue  # connects nothing; not a broker
        # Betweenness is the primary signal, not reach. Reach alone elevates
        # hubs: an aggregator account that 32 mules pay into touches everything,
        # but removing it disconnects nothing that was not already converging
        # there. Betweenness measures the opposite property — lying on paths
        # that have no alternative — which is what a broker actually provides.
        ranked.append((node, score, reach))
    ranked.sort(key=lambda r: (-r[1], -r[2]))

    out = []
    for node, score, reach in ranked[:top]:
        payload = _node_payload(g, node)
        payload["centrality"] = round(score, 3)
        payload["flagged_reach"] = reach
        direct = payload["score"] > 0
        payload["explanation"] = (
            f"{payload['label']} connects {reach} separately flagged entities "
            f"and lies on {int(score)} of the shortest paths between them. "
            + ("It also trips behavioural rules in its own right."
               if direct else
               "It carries no findings of its own — visible only in the structure, "
               "which is precisely how a controller stays out of the evidence.")
        )
        out.append(payload)
    return out


def communities(g: nx.MultiDiGraph, min_size: int = 3) -> list[dict]:
    """Louvain clustering, labelled in plain English.

    AGENTS.md: 'A coloured blob with no label teaches nothing.' Each cluster is
    described by what it actually does — how much moved, over how many accounts.
    """
    h = _undirected(g)
    if h.number_of_nodes() < min_size:
        return []
    found = nx.community.louvain_communities(h, weight="weight", seed=7)

    out = []
    for i, members in enumerate(sorted(found, key=len, reverse=True)):
        if len(members) < min_size:
            continue
        accounts = [n for n in members if g.nodes[n].get("kind") == "account"]
        numbers = [n for n in members if g.nodes[n].get("kind") == "msisdn"]
        moved = sum(d.get("amount", 0) or 0 for u, v, d in g.edges(data=True)
                    if u in members and v in members and d.get("kind") == "transfer")
        peak = max((g.nodes[n].get("score", 0.0) for n in members), default=0.0)

        if accounts and moved > 0:
            label = (f"Fund-movement cluster — {len(accounts)} accounts, "
                     f"Rs {moved:,.0f} moved between them")
        elif numbers:
            label = f"Communication cluster — {len(numbers)} numbers in contact"
        else:
            label = f"Mixed cluster — {len(members)} entities"

        out.append({
            "cluster_id": f"C{i + 1}", "label": label, "size": len(members),
            "accounts": len(accounts), "numbers": len(numbers),
            "amount_moved": round(moved, 2), "peak_score": round(peak, 1),
            "members": sorted(members)[:40],
        })
    return out


def graph_stats(g: nx.MultiDiGraph) -> dict:
    kinds: dict[str, int] = {}
    for _, data in g.nodes(data=True):
        kinds[data.get("kind", "unknown")] = kinds.get(data.get("kind", "unknown"), 0) + 1
    edge_kinds: dict[str, int] = {}
    for _, _, data in g.edges(data=True):
        edge_kinds[data.get("kind", "link")] = edge_kinds.get(data.get("kind", "link"), 0) + 1
    return {"nodes": g.number_of_nodes(), "edges": g.number_of_edges(),
            "node_kinds": kinds, "edge_kinds": edge_kinds}


def money_flow(g: nx.MultiDiGraph, ctx, source: str | None = None,
               max_per_layer: int = 12) -> dict:
    """Layered view of where the victim's money went.

    A ranked list of transactions answers "what happened"; it does not answer
    "where did the money go", which is the question an investigating officer
    actually has and the one a freeze request depends on. Layers are derived by
    walking transfer edges outward from the origin account, so the depth of the
    chain is discovered rather than assumed.

    Returns a structure a layered flow diagram can render directly: nodes
    carrying their layer index and running total, and edges carrying amounts.
    """
    accounts = {n for n, d in g.nodes(data=True) if d.get("kind") == "account"}
    if not accounts:
        return {"layers": [], "edges": [], "note": "no accounts in graph"}

    # Origin: the account with the largest outflow and no meaningful inflow —
    # that is the victim, whoever they are, without hardcoding an identity.
    if source is None:
        best, best_out = None, 0.0
        for account in accounts:
            out = sum(d.get("amount", 0) or 0
                      for _, _, d in g.out_edges(account, data=True)
                      if d.get("kind") == "transfer")
            inn = sum(d.get("amount", 0) or 0
                      for _, _, d in g.in_edges(account, data=True)
                      if d.get("kind") == "transfer")
            if out > best_out and out > inn * 1.5:
                best, best_out = account, out
        source = best
    if source is None or source not in g:
        return {"layers": [], "edges": [], "note": "no origin account identified"}

    # Breadth-first over transfer edges: layer index is hop distance from origin.
    layer_of: dict[str, int] = {source: 0}
    frontier = [source]
    while frontier:
        nxt = []
        for node in frontier:
            for _, dst, data in g.out_edges(node, data=True):
                if data.get("kind") != "transfer" or dst in layer_of:
                    continue
                layer_of[dst] = layer_of[node] + 1
                nxt.append(dst)
        frontier = nxt

    received: dict[str, float] = {}
    for node in layer_of:
        received[node] = sum(d.get("amount", 0) or 0
                             for _, _, d in g.in_edges(node, data=True)
                             if d.get("kind") == "transfer")
    received[source] = sum(d.get("amount", 0) or 0
                           for _, _, d in g.out_edges(source, data=True)
                           if d.get("kind") == "transfer")

    # Keep the largest movers per layer. A demo canvas cannot show 30 accounts
    # legibly, and the small ones do not change the officer's next action.
    by_layer: dict[int, list[str]] = {}
    for node, layer in layer_of.items():
        by_layer.setdefault(layer, []).append(node)
    kept: set[str] = set()
    layers = []
    for layer in sorted(by_layer):
        members = sorted(by_layer[layer], key=lambda n: -received.get(n, 0))
        shown = members[:max_per_layer]
        kept |= set(shown)
        layers.append({
            "layer": layer,
            "label": ("Victim account" if layer == 0 else
                      f"Layer {layer}" if layer < 3 else "Pooling / exit"),
            "hidden": max(0, len(members) - len(shown)),
            "nodes": [
                {
                    "id": n, "label": g.nodes[n].get("label", n),
                    "amount": round(received.get(n, 0), 2),
                    "score": round(g.nodes[n].get("score", 0.0), 1),
                    "cash_out": any(
                        t.channel in ("ATM", "POS") for t in ctx.txns_by_account.get(n, [])),
                }
                for n in shown
            ],
        })

    edges = [
        {"source": u, "target": v, "amount": round(d.get("amount", 0) or 0, 2),
         "count": d.get("count", 1)}
        for u, v, d in g.edges(data=True)
        if d.get("kind") == "transfer" and u in kept and v in kept
    ]
    edges.sort(key=lambda e: -e["amount"])
    total = sum(e["amount"] for e in edges if e["source"] == source)
    return {"layers": layers, "edges": edges, "origin": source,
            "total": round(total, 2), "depth": max(by_layer) if by_layer else 0,
            "note": f"{len(layer_of)} accounts across {max(by_layer) + 1} layers"}
