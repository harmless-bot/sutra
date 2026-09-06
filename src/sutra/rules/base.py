"""Rule framework.

AGENTS.md states the contract: a rule that outputs only a score is useless to an
officer and dangerous in court. Every rule must carry five parts, and this
module makes that structural rather than aspirational — `Rule` cannot be
subclassed without supplying all five, and `Finding` cannot be constructed
without the evidence that produced it.

The `standalone` flag encodes the minimum-corroboration policy: TEL-04, TEL-06
and SOC-05 are configured never to raise an alert on their own, because each has
a common innocent explanation. They contribute to composites only.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any, ClassVar

from sutra.schema import Confidence, Domain


@dataclass(frozen=True)
class Evidence:
    """One concrete fact supporting a finding, traceable to its source row."""

    description: str
    source_id: str | None = None
    row_ref: int | None = None
    value: Any = None

    def __str__(self) -> str:
        return self.description


@dataclass
class Finding:
    """A rule hit against one entity.

    `confidence` is the tier from AGENTS.md and governs what may reach a
    court-facing export. Most behavioural rules produce INFERRED findings:
    they describe a pattern, which is an investigative lead, not proof of a
    fact about a person.
    """

    rule_id: str
    rule_name: str
    entity: str                       # the identifier the finding is about
    entity_kind: str                  # account | msisdn | imei | handle
    domain: Domain
    headline: str                     # plain English, with the actual numbers
    evidence: list[Evidence] = field(default_factory=list)
    confidence: Confidence = Confidence.INFERRED
    weight: float = 1.0               # contribution to the composite score
    context: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not self.evidence:
            raise ValueError(
                f"{self.rule_id} produced a finding with no evidence; "
                "every finding must be traceable to source records"
            )


class Rule(ABC):
    """Base class for every detection rule.

    Subclasses declare the five mandatory parts as class attributes. They are
    validated at subclass creation time, so an incomplete rule fails loudly at
    import rather than silently shipping an unexplainable alert.
    """

    rule_id: ClassVar[str]
    name: ClassVar[str]
    domain: ClassVar[Domain]

    #: 1. the observable pattern, with thresholds
    trigger: ClassVar[str]
    #: 2. the operational purpose the behaviour serves
    why: ClassVar[str]
    #: 3. the legitimate behaviour that looks identical, and the guard applied
    innocent_explanation: ClassVar[str]
    #: 4. what else must be true before this rises from lead to finding
    corroboration: ClassVar[str]
    #: 5. the concrete next step for the officer
    action: ClassVar[str]

    #: may this rule raise an alert alone, or only contribute to a composite?
    standalone: ClassVar[bool] = True
    #: relative contribution to the Syndicate Probability Score
    weight: ClassVar[float] = 1.0

    _REQUIRED: ClassVar[tuple[str, ...]] = (
        "rule_id", "name", "domain", "trigger", "why",
        "innocent_explanation", "corroboration", "action",
    )

    def __init_subclass__(cls, **kwargs) -> None:
        super().__init_subclass__(**kwargs)
        if ABC in cls.__bases__:
            return
        missing = [f for f in cls._REQUIRED if not getattr(cls, f, None)]
        if missing:
            raise TypeError(
                f"{cls.__name__} is missing required rule documentation: {missing}. "
                "See AGENTS.md - every rule needs trigger, why, innocent "
                "explanation, corroboration and action."
            )

    @abstractmethod
    def evaluate(self, ctx: RuleContext) -> Iterable[Finding]:
        """Yield a Finding per entity that trips this rule."""

    # -- convenience ----------------------------------------------------

    def describe(self) -> dict[str, str]:
        """The rule card an officer sees when they ask 'why did this fire?'"""
        return {
            "id": self.rule_id,
            "name": self.name,
            "domain": str(self.domain),
            "trigger": self.trigger,
            "why": self.why,
            "innocent_explanation": self.innocent_explanation,
            "corroboration": self.corroboration,
            "action": self.action,
            "standalone": str(self.standalone),
        }


# --- registry --------------------------------------------------------------

_REGISTRY: dict[str, type[Rule]] = {}


def register(cls: type[Rule]) -> type[Rule]:
    """Decorator: add a rule to the library."""
    if cls.rule_id in _REGISTRY:
        raise ValueError(f"duplicate rule id {cls.rule_id}")
    _REGISTRY[cls.rule_id] = cls
    return cls


def all_rules() -> list[Rule]:
    return [cls() for cls in sorted(_REGISTRY.values(), key=lambda c: c.rule_id)]


def get_rule(rule_id: str) -> Rule:
    return _REGISTRY[rule_id]()


# Imported late to avoid a cycle: RuleContext needs the schema, rules need this.
from sutra.rules.context import RuleContext  # noqa: E402  (deliberate: breaks an import cycle)
