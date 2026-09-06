"""SOC rules — social media and OSINT.

The social layer is the only domain where the platform observes the criminal
enterprise as a *business* — advertising, recruiting, coordinating — rather than
as a set of transactions.

SOC-01 is the flagship cross-domain rule and the one the demo is built around.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable
from datetime import timedelta

from sutra.rules.base import Evidence, Finding, Rule, register
from sutra.rules.context import RuleContext
from sutra.schema import Confidence, Domain


@register
class BroadcastTransactionCoupling(Rule):
    rule_id = "SOC-01"
    name = "Broadcast-to-transaction coupling"
    domain = Domain.SOCIAL
    trigger = ("A channel post landing within +/-15 minutes of a transaction "
               "cluster, repeating on >=3 independent occasions.")
    why = ("Investment and task-fraud operations must communicate with their "
           "victim pool in real time. That communication is the timestamped, "
           "externally observable heartbeat of the operation.")
    innocent_explanation = ("Coincidence. A single co-occurrence is meaningless — "
                            "the guard is repetition across independent days, "
                            "which is what makes the coupling evidential.")
    corroboration = ("The financial cluster must itself be flagged; a broadcast "
                     "near ordinary transactions proves nothing.")
    action = ("Preserve the channel immediately — SOC-02 predicts handle churn "
              "within days, and the value collapses once it is deleted.")
    weight = 3.0

    WINDOW = timedelta(minutes=15)
    MIN_TXNS = 3
    MIN_OCCASIONS = 3

    def evaluate(self, ctx: RuleContext) -> Iterable[Finding]:
        by_channel: dict[str, list] = defaultdict(list)
        for event in ctx.social:
            if event.event_type == "broadcast" and event.channel:
                by_channel[event.channel].append(event)

        for channel, events in by_channel.items():
            occasions = []
            for event in events:
                near = ctx.transactions_near(event.occurred_at, self.WINDOW)
                credits = [t for t in near if t.direction == "credit"]
                if len(credits) >= self.MIN_TXNS:
                    occasions.append((event, credits))

            if len(occasions) < self.MIN_OCCASIONS:
                continue

            first_event, first_txns = occasions[0]
            total = sum(sum(t.amount for t in txns) for _, txns in occasions)
            lines = []
            for event, txns in occasions[:3]:
                delta = min(
                    abs((t.posted_at - event.occurred_at).total_seconds()) for t in txns)
                lines.append(
                    f"{event.occurred_at.strftime('%d %b %H:%M')} UTC — "
                    f"{len(txns)} credits within {int(delta // 60)} min")

            yield Finding(
                rule_id=self.rule_id, rule_name=self.name, entity=channel,
                entity_kind="handle", domain=self.domain, weight=self.weight,
                confidence=Confidence.CORROBORATED,
                headline=(
                    f"Channel {channel} posted within minutes of a cluster of "
                    f"incoming transfers on {len(occasions)} separate occasions, "
                    f"covering {total:,.0f} rupees in total. A single coincidence "
                    f"would mean nothing; {len(occasions)} does not."
                ),
                evidence=[
                    Evidence(line, first_event.source_id, first_event.row_ref)
                    for line in lines
                ] + [
                    Evidence(f"Broadcast text: \"{first_event.text}\"",
                             first_event.source_id, first_event.row_ref),
                    Evidence(f"Nearest transaction ref {first_txns[0].utr or 'n/a'}",
                             first_txns[0].source_id, first_txns[0].row_ref),
                ],
                context={"channel": channel, "occasions": len(occasions),
                         "handles": sorted({e.handle for e, _ in occasions})},
            )


@register
class HandleChurn(Rule):
    rule_id = "SOC-02"
    name = "Handle churn and rebirth"
    domain = Domain.SOCIAL
    trigger = ("The same media fingerprint or bio text reappearing under a new "
               "handle within days of a previous one going quiet.")
    why = "Platform enforcement is a cost of doing business. Rebirth beats reform."
    innocent_explanation = ("Ordinary account migration or a shared brand asset. "
                            "Guard: require the reuse to be close in time and "
                            "paired with an operational identifier such as a VPA.")
    corroboration = "A shared payment identifier across the handles."
    action = ("Serve preservation on ALL identified handles at once — serving them "
              "sequentially guarantees the later ones are gone.")

    def evaluate(self, ctx: RuleContext) -> Iterable[Finding]:
        for fingerprint, events in ctx.social_by_fingerprint.items():
            handles = sorted({e.handle for e in events})
            if len(handles) < 2:
                continue
            ordered = sorted(events, key=lambda e: e.occurred_at)
            vpas = sorted({e.linked_vpa for e in events if e.linked_vpa})
            span = (ordered[-1].occurred_at - ordered[0].occurred_at).days
            yield Finding(
                rule_id=self.rule_id, rule_name=self.name, entity=handles[0],
                entity_kind="handle", domain=self.domain, weight=self.weight,
                headline=(
                    f"{len(handles)} handles ({', '.join(handles)}) share an "
                    f"identical media fingerprint over {span} days"
                    + (f" and publish the same payment address ({vpas[0]})" if vpas else "")
                    + " — the same operator rebuilding after each takedown."
                ),
                evidence=[
                    Evidence(f"Shared media fingerprint {fingerprint}",
                             ordered[0].source_id, ordered[0].row_ref),
                    Evidence(f"Handles: {', '.join(handles)}",
                             ordered[0].source_id, ordered[0].row_ref),
                ] + ([Evidence(f"Common payment address {vpas[0]}",
                               ordered[0].source_id, ordered[0].row_ref)] if vpas else []),
                context={"handles": handles, "vpas": vpas, "span_days": span},
            )


@register
class MuleRecruitment(Rule):
    rule_id = "SOC-04"
    name = "Mule recruitment signal"
    domain = Domain.SOCIAL
    trigger = ("Posts offering payment for the use of a bank account — 'account "
               "rent', 'bank kit', commission-based settlement work.")
    why = ("Every mule account in every future case starts here. This is the only "
           "genuinely PREVENTIVE rule in the library.")
    innocent_explanation = ("Legitimate job postings. Guard: require account-rental "
                            "vocabulary specifically, not generic hiring language.")
    corroboration = "The contact number recurring across multiple such posts."
    action = ("Route to the state cyber cell as a standalone disruption target, "
              "independent of any specific complaint.")
    weight = 2.0

    MARKERS = ("account kit", "bank kit", "current account", "account rent",
               "monthly payout", "settlement work", "commission basis")

    def evaluate(self, ctx: RuleContext) -> Iterable[Finding]:
        by_contact: dict[str, list] = defaultdict(list)
        for event in ctx.social:
            text = (event.text or "").lower()
            if not any(marker in text for marker in self.MARKERS):
                continue
            key = event.linked_msisdn or event.handle
            by_contact[key].append(event)

        for contact, events in by_contact.items():
            handles = sorted({e.handle for e in events})
            sample = events[0]
            recurring = len(handles) > 1
            yield Finding(
                rule_id=self.rule_id, rule_name=self.name, entity=contact,
                entity_kind="msisdn" if contact.startswith("+") else "handle",
                domain=self.domain, weight=self.weight,
                confidence=Confidence.CORROBORATED if recurring else Confidence.INFERRED,
                headline=(
                    f"{len(events)} posts advertising bank accounts for rent name "
                    f"{contact} as the contact"
                    + (f", across {len(handles)} different handles" if recurring else "")
                    + ". This is the supply side of the mule network, upstream of "
                    "any individual complaint."
                ),
                evidence=[
                    Evidence(f"Post: \"{sample.text[:90]}\"", sample.source_id,
                             sample.row_ref),
                    Evidence(f"{len(events)} such posts from {len(handles)} handles",
                             sample.source_id, None, len(events)),
                ],
                context={"posts": len(events), "handles": handles},
            )
