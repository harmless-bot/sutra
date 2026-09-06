"""Rule evaluation and the Syndicate Probability Score.

Three scoring constraints from AGENTS.md are implemented here, not merely
documented:

1. **Cross-domain hits weigh more than same-domain hits.** Three financial rules
   on one account is a suspicious account; one financial plus one telecom plus
   one social rule on one entity is a syndicate. Implemented as a multiplier on
   the number of distinct domains represented.
2. **Never shown without its reasons.** `EntityScore` carries the ordered
   findings that produced it; there is no code path that yields a bare number.
3. **Recency decays.** Triage is about where action is still possible, so old
   findings contribute less.

The `standalone` policy is enforced at assembly time: a rule marked
``standalone = False`` (TEL-04, TEL-06, SOC-05) cannot by itself raise an alert,
though it still contributes to an entity that has other findings.
"""

from __future__ import annotations

import math
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import UTC, datetime

# Import for side effect: each module registers its rules on import.
from sutra.rules import financial, social, telecom  # noqa: F401
from sutra.rules.base import Finding, Rule, all_rules, get_rule
from sutra.rules.context import RuleContext
from sutra.schema import Confidence, Domain

HALF_LIFE_DAYS = 45.0
CROSS_DOMAIN_MULTIPLIER = {1: 1.0, 2: 1.6, 3: 2.4}


@dataclass
class EntityScore:
    """A scored entity, inseparable from the findings that explain it."""

    entity: str
    entity_kind: str
    findings: list[Finding] = field(default_factory=list)
    score: float = 0.0
    alertable: bool = False
    #: human-readable name once rolled up to an identity
    label: str = ""
    #: the resolved identity, when this entry represents one
    identity: object | None = None

    @property
    def domains(self) -> set[Domain]:
        return {f.domain for f in self.findings}

    @property
    def rule_ids(self) -> list[str]:
        return [f.rule_id for f in self.findings]

    @property
    def best_confidence(self) -> Confidence:
        order = [Confidence.INFERRED, Confidence.CORROBORATED, Confidence.CONFIRMED]
        return max((f.confidence for f in self.findings), key=order.index,
                   default=Confidence.INFERRED)

    def reasons(self) -> list[str]:
        """The ordered explanation an officer sees when they interrogate a score."""
        return [f"{f.rule_id} {f.rule_name}: {f.headline}"
                for f in sorted(self.findings, key=lambda f: -f.weight)]


@dataclass
class Assessment:
    """The full result of running the rule library over a case."""

    entities: dict[str, EntityScore] = field(default_factory=dict)
    findings: list[Finding] = field(default_factory=list)
    evaluated_at: datetime = field(default_factory=lambda: datetime.now(UTC))

    def ranked(self, limit: int | None = None, alertable_only: bool = True
               ) -> list[EntityScore]:
        rows = [e for e in self.entities.values()
                if e.alertable or not alertable_only]
        rows.sort(key=lambda e: (-e.score, e.entity))
        return rows[:limit] if limit else rows

    def by_rule(self) -> dict[str, list[Finding]]:
        out: dict[str, list[Finding]] = defaultdict(list)
        for f in self.findings:
            out[f.rule_id].append(f)
        return dict(out)

    def summary(self) -> dict[str, object]:
        fired = self.by_rule()
        return {
            "rules_fired": sorted(fired),
            "findings": len(self.findings),
            "entities_scored": len(self.entities),
            "entities_alertable": sum(1 for e in self.entities.values() if e.alertable),
            "per_rule": {rid: len(v) for rid, v in sorted(fired.items())},
        }


def _recency_factor(finding: Finding, now: datetime) -> float:
    """Exponential decay on the finding's own timestamp, where it has one."""
    stamp = finding.context.get("at") or finding.context.get("ended")
    if not isinstance(stamp, str):
        return 1.0
    try:
        when = datetime.fromisoformat(stamp)
    except ValueError:
        return 1.0
    if when.tzinfo is None:
        when = when.replace(tzinfo=UTC)
    age_days = max(0.0, (now - when).total_seconds() / 86_400)
    return 0.5 ** (age_days / HALF_LIFE_DAYS)


def evaluate(ctx: RuleContext, rules: list[Rule] | None = None) -> Assessment:
    """Run the rule library over a case and score every entity that trips one."""
    rules = rules or all_rules()
    assessment = Assessment()
    now = assessment.evaluated_at

    standalone_ok: dict[str, bool] = {}
    for rule in rules:
        standalone_ok[rule.rule_id] = rule.standalone
        for finding in rule.evaluate(ctx):
            assessment.findings.append(finding)
            entry = assessment.entities.setdefault(
                finding.entity,
                EntityScore(entity=finding.entity, entity_kind=finding.entity_kind),
            )
            entry.findings.append(finding)

    for entry in assessment.entities.values():
        base = sum(f.weight * _recency_factor(f, now) for f in entry.findings)
        multiplier = CROSS_DOMAIN_MULTIPLIER.get(len(entry.domains), 2.4)
        raw = base * multiplier
        # Squash to 0..100 so the number is comparable across cases. The curve
        # is deliberately gentle: officers rank by it, they do not read it as a
        # probability, and presenting it as one would be dishonest.
        entry.score = round(100 * (1 - math.exp(-raw / 6.0)), 1)

        # Minimum-corroboration policy: an entity whose ONLY findings come from
        # non-standalone rules is a lead, not an alert.
        entry.alertable = any(standalone_ok.get(f.rule_id, True) for f in entry.findings)

    return assessment


def rule_catalogue() -> list[dict[str, str]]:
    """The full rule library as officer-readable cards."""
    return [rule.describe() for rule in all_rules()]


def rollup_to_identities(assessment: Assessment, index: dict) -> Assessment:
    """Re-key an assessment by resolved identity rather than raw identifier.

    This is what makes the cross-domain multiplier real. Before rollup, a mule's
    bank account and the phone registered against it are two entities, each
    scored within a single domain. After it they are one actor whose findings
    span finance and telecom, and the multiplier in `evaluate` engages exactly
    as AGENTS.md specifies.

    Entities with no resolved identity are carried through unchanged — an
    identifier we could not join to anything is still worth alerting on.
    """
    rolled = Assessment(findings=assessment.findings,
                        evaluated_at=assessment.evaluated_at)

    for entity, entry in assessment.entities.items():
        identity = index.get(entity)
        if identity is None:
            key, kind, label = entity, entry.entity_kind, entity
        else:
            key, kind, label = identity.identity_id, "identity", identity.label
        target = rolled.entities.setdefault(
            key, EntityScore(entity=key, entity_kind=kind))
        target.findings.extend(entry.findings)
        target.label = label
        if identity is not None:
            target.identity = identity

    now = rolled.evaluated_at
    for entry in rolled.entities.values():
        base = sum(f.weight * _recency_factor(f, now) for f in entry.findings)
        multiplier = CROSS_DOMAIN_MULTIPLIER.get(len(entry.domains), 2.4)
        entry.score = round(100 * (1 - math.exp(-base * multiplier / 6.0)), 1)
        entry.alertable = any(
            get_rule(f.rule_id).standalone for f in entry.findings)
    return rolled
