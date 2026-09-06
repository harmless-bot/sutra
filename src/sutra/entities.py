"""Entity resolution — collapsing identifiers into identities.

The problem this solves, in the terms AGENTS.md uses: an account and a phone
number are two identifiers, but they may be one person. Until they are joined,
the scorer treats them as separate entities, the cross-domain multiplier never
engages, and a syndicate scores as a handful of unrelated financial alerts.

The chain of introductions
--------------------------
Every join here is a shared value appearing in two records:

    account  --(KYC registered mobile)--   msisdn      CONFIRMED
    msisdn   --(CDR)--                     imei/imsi   CONFIRMED
    handle   --(platform disclosure)--     msisdn      CONFIRMED
    handle   --(published VPA)--           account     CORROBORATED
    account  --(shared mobile/address)--   account     CORROBORATED
    person   --(name similarity)--         person      INFERRED

Confidence discipline
---------------------
The tier of an identity is the *weakest* link used to build it. That is
deliberate and it is the whole point: an identity assembled through one
probabilistic name match is an investigative lead, not a fact, no matter how
many confirmed links sit elsewhere in the cluster. `Identity.court_safe` is the
single predicate the export path checks.

Merging is union-find over identifiers. Inferred links are applied last and
only where they do not merge two clusters that each already carry confirmed
links — two well-established identities are not silently fused on a name
resemblance.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field

from rapidfuzz import fuzz

from sutra.rules.context import RuleContext
from sutra.schema import Confidence

# Confidence ordering, weakest first.
_ORDER = [Confidence.INFERRED, Confidence.CORROBORATED, Confidence.CONFIRMED]

NAME_SIMILARITY = 92  # Jaro-Winkler-ish threshold for "Mohd." vs "Mohammad"


@dataclass(frozen=True)
class Link:
    """One join between two identifiers, and the evidence for it."""

    left: str
    right: str
    basis: str                      # human-readable reason
    confidence: Confidence
    source_id: str | None = None
    row_ref: int | None = None


@dataclass
class Identity:
    """A cluster of identifiers believed to be one real-world actor."""

    identity_id: str
    identifiers: dict[str, set[str]] = field(default_factory=lambda: defaultdict(set))
    links: list[Link] = field(default_factory=list)
    label: str = ""

    @property
    def confidence(self) -> Confidence:
        """The weakest link in the cluster — never the strongest."""
        if not self.links:
            return Confidence.CONFIRMED  # a lone identifier is itself, trivially
        return min((ln.confidence for ln in self.links), key=_ORDER.index)

    @property
    def court_safe(self) -> bool:
        """May this identity appear in a court-facing export?

        AGENTS.md: inferred links are excluded by default. An identity whose
        assembly depended on a probabilistic match is a lead.
        """
        return self.confidence is not Confidence.INFERRED

    @property
    def domains(self) -> set[str]:
        mapping = {"account": "financial", "msisdn": "telecom", "imei": "telecom",
                   "imsi": "telecom", "handle": "social", "vpa": "financial"}
        return {mapping[k] for k in self.identifiers if k in mapping}

    def all_ids(self) -> set[str]:
        return {v for values in self.identifiers.values() for v in values}

    def summary(self) -> dict:
        return {
            "identity_id": self.identity_id,
            "label": self.label,
            "confidence": self.confidence.value,
            "court_safe": self.court_safe,
            "domains": sorted(self.domains),
            "identifiers": {k: sorted(v) for k, v in sorted(self.identifiers.items())},
            "links": [
                {"left": ln.left, "right": ln.right, "basis": ln.basis,
                 "confidence": ln.confidence.value, "source_id": ln.source_id}
                for ln in self.links
            ],
        }


class _UnionFind:
    def __init__(self) -> None:
        self.parent: dict[str, str] = {}

    def add(self, key: str) -> None:
        self.parent.setdefault(key, key)

    def find(self, key: str) -> str:
        self.add(key)
        root = key
        while self.parent[root] != root:
            root = self.parent[root]
        while self.parent[key] != root:  # path compression
            self.parent[key], key = root, self.parent[key]
        return root

    def union(self, a: str, b: str) -> None:
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.parent[rb] = ra


def _key(kind: str, value: str) -> str:
    return f"{kind}:{value}"


class EntityResolver:
    """Builds identities from a case's records."""

    def __init__(self, ctx: RuleContext) -> None:
        self.ctx = ctx
        self.links: list[Link] = []

    # -- link discovery --------------------------------------------------

    def _confirmed_links(self) -> Iterable[Link]:
        """Exact matches on unique identifiers in lawfully obtained records."""
        # account <-> registered mobile, from the bank's KYC response
        for profile in self.ctx.profiles:
            if profile.registered_msisdn:
                yield Link(
                    _key("account", profile.account),
                    _key("msisdn", profile.registered_msisdn),
                    f"Bank KYC lists {profile.registered_msisdn} as the registered "
                    f"mobile for account {profile.account}",
                    Confidence.CONFIRMED, profile.source_id, profile.row_ref,
                )

        # msisdn <-> imei / imsi, from the CDR
        seen: set[tuple[str, str]] = set()
        for call in self.ctx.calls:
            if not call.imei:
                continue
            pair = (call.caller, call.imei)
            if pair in seen:
                continue
            seen.add(pair)
            yield Link(
                _key("msisdn", call.caller), _key("imei", call.imei),
                f"CDR records {call.caller} operating on handset {call.imei}",
                Confidence.CONFIRMED, call.source_id, call.row_ref,
            )

        for session in self.ctx.sessions:
            if session.imei:
                pair = (session.msisdn, session.imei)
                if pair in seen:
                    continue
                seen.add(pair)
                yield Link(
                    _key("msisdn", session.msisdn), _key("imei", session.imei),
                    f"IPDR records {session.msisdn} on handset {session.imei}",
                    Confidence.CONFIRMED, session.source_id, session.row_ref,
                )

        # handle <-> msisdn, only where the platform confirmed it
        for event in self.ctx.social:
            if event.linked_msisdn:
                yield Link(
                    _key("handle", event.handle),
                    _key("msisdn", event.linked_msisdn),
                    f"Platform disclosure links {event.handle} to "
                    f"{event.linked_msisdn}",
                    Confidence.CONFIRMED, event.source_id, event.row_ref,
                )

    def _corroborated_links(self) -> Iterable[Link]:
        """Inferences backed by two independent domains."""
        # Accounts sharing a registered mobile or address (this is also FIN-06).
        by_mobile: dict[str, list] = defaultdict(list)
        by_address: dict[str, list] = defaultdict(list)
        for profile in self.ctx.profiles:
            if profile.registered_msisdn:
                by_mobile[profile.registered_msisdn].append(profile)
            if profile.address:
                by_address[profile.address.lower()].append(profile)

        for mobile, profiles in by_mobile.items():
            if len(profiles) < 2:
                continue
            anchor = profiles[0]
            for other in profiles[1:]:
                yield Link(
                    _key("account", anchor.account), _key("account", other.account),
                    f"Both accounts registered to the same mobile {mobile}",
                    Confidence.CORROBORATED, other.source_id, other.row_ref,
                )

        for profiles in by_address.values():
            if len(profiles) < 2:
                continue
            anchor = profiles[0]
            for other in profiles[1:]:
                if anchor.registered_msisdn == other.registered_msisdn:
                    continue  # already joined on the stronger mobile link
                yield Link(
                    _key("account", anchor.account), _key("account", other.account),
                    "Both accounts registered at the same address",
                    Confidence.CORROBORATED, other.source_id, other.row_ref,
                )

        # A handle publishing a VPA whose local part matches an account holder.
        holders = {p.holder_name.lower().replace(" ", "."): p
                   for p in self.ctx.profiles}
        for event in self.ctx.social:
            if not event.linked_vpa:
                continue
            local = event.linked_vpa.split("@")[0].lower()
            if (profile := holders.get(local)) is not None:
                yield Link(
                    _key("handle", event.handle), _key("account", profile.account),
                    f"Handle publishes payment address {event.linked_vpa}, whose "
                    f"identifier matches account holder {profile.holder_name}",
                    Confidence.CORROBORATED, event.source_id, event.row_ref,
                )

    def _inferred_links(self) -> Iterable[Link]:
        """Probabilistic only. Leads, never facts."""
        profiles = list(self.ctx.profiles)
        for i, a in enumerate(profiles):
            for b in profiles[i + 1:]:
                if a.registered_msisdn and a.registered_msisdn == b.registered_msisdn:
                    continue  # already confirmed elsewhere
                score = fuzz.token_sort_ratio(a.holder_name.lower(),
                                              b.holder_name.lower())
                if score < NAME_SIMILARITY or a.holder_name == b.holder_name:
                    continue
                yield Link(
                    _key("account", a.account), _key("account", b.account),
                    f"Holder names '{a.holder_name}' and '{b.holder_name}' are "
                    f"{score}% similar — possible same person, NOT established",
                    Confidence.INFERRED, b.source_id, b.row_ref,
                )

    # -- resolution ------------------------------------------------------

    def resolve(self) -> list[Identity]:
        uf = _UnionFind()
        confirmed = list(self._confirmed_links())
        corroborated = list(self._corroborated_links())
        inferred = list(self._inferred_links())

        for link in confirmed + corroborated:
            uf.union(link.left, link.right)

        # Inferred links may not fuse two clusters that already carry
        # confirmed evidence — that would launder a guess into an identity.
        strong_roots = {uf.find(link.left) for link in confirmed}
        applied_inferred: list[Link] = []
        for link in inferred:
            ra, rb = uf.find(link.left), uf.find(link.right)
            if ra != rb and ra in strong_roots and rb in strong_roots:
                continue
            uf.union(link.left, link.right)
            applied_inferred.append(link)

        self.links = confirmed + corroborated + applied_inferred

        clusters: dict[str, Identity] = {}
        for link in self.links:
            root = uf.find(link.left)
            identity = clusters.setdefault(root, Identity(identity_id=root))
            identity.links.append(link)
            for key in (link.left, link.right):
                kind, _, value = key.partition(":")
                identity.identifiers[kind].add(value)

        for identity in clusters.values():
            identity.label = self._label(identity)
        return sorted(clusters.values(),
                      key=lambda i: (-len(i.all_ids()), i.identity_id))

    def _label(self, identity: Identity) -> str:
        """A human-readable name for the cluster, preferring the KYC holder."""
        for account in sorted(identity.identifiers.get("account", ())):
            if (profile := self.ctx.profile_by_account.get(account)) is not None:
                return profile.holder_name
        for kind in ("msisdn", "handle", "imei"):
            if values := sorted(identity.identifiers.get(kind, ())):
                return values[0]
        return identity.identity_id


def resolve_identities(ctx: RuleContext) -> list[Identity]:
    return EntityResolver(ctx).resolve()


def identity_index(identities: list[Identity]) -> dict[str, Identity]:
    """Map every raw identifier to the identity that contains it."""
    index: dict[str, Identity] = {}
    for identity in identities:
        for value in identity.all_ids():
            index[value] = identity
    return index
