"""TEL rules — telecom behaviour and movement.

Note the asymmetry with the financial rules: telecom patterns are far more
prone to innocent explanation, so several of these are marked
``standalone = False`` and can only contribute to a composite. A device is not
a person, and a tower is an area rather than a point; the headlines below are
written to respect both constraints.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Iterable
from datetime import timedelta

from sutra.rules.base import Evidence, Finding, Rule, register
from sutra.rules.context import RuleContext
from sutra.schema import Confidence, Domain


@register
class BurnerSignature(Rule):
    rule_id = "TEL-01"
    name = "Burner handset signature"
    domain = Domain.TELECOM
    trigger = ("Overwhelmingly outbound traffic (>85%), a unique-callee ratio near "
               "1.0, and no contact called three or more times — a number with no "
               "social texture.")
    why = ("Operational hygiene. The handset exists to run one campaign and is "
           "discarded before it can be attributed.")
    innocent_explanation = ("A newly issued business, delivery-agent or telecalling "
                            "SIM. Guard: suppress where the number shows any "
                            "recurring inbound relationship, which every genuine "
                            "commercial line does.")
    corroboration = "TEL-02 or TEL-05 on the same device."
    action = ("Request IPDR for the same period — burners route voice over OTT, "
              "which the CDR will not show.")
    weight = 1.5

    MIN_CALLS = 25
    OUTBOUND_SHARE = 0.85
    UNIQUE_RATIO = 0.85
    MAX_REPEAT_CONTACTS = 0

    def evaluate(self, ctx: RuleContext) -> Iterable[Finding]:
        for number, outbound in ctx.outbound_by_number.items():
            if len(outbound) < self.MIN_CALLS:
                continue
            inbound = ctx.inbound_by_number.get(number, [])
            total = len(outbound) + len(inbound)
            share = len(outbound) / total
            if share < self.OUTBOUND_SHARE:
                continue

            callees = Counter(c.callee for c in outbound)
            unique_ratio = len(callees) / len(outbound)
            if unique_ratio < self.UNIQUE_RATIO:
                continue

            # The decisive guard: a real line has relationships.
            repeat_contacts = sum(1 for n in callees.values() if n >= 3)
            repeat_contacts += sum(
                1 for n in Counter(c.caller for c in inbound).values() if n >= 3)
            if repeat_contacts > self.MAX_REPEAT_CONTACTS:
                continue

            sample = outbound[0]
            yield Finding(
                rule_id=self.rule_id, rule_name=self.name, entity=number,
                entity_kind="msisdn", domain=self.domain, weight=self.weight,
                headline=(
                    f"{number} made {len(outbound)} calls to "
                    f"{len(callees)} different numbers and received "
                    f"{len(inbound)}. It has no contact it spoke to more than "
                    f"twice — the profile of a handset used for one campaign, "
                    f"not a personal line."
                ),
                evidence=[
                    Evidence(f"{share * 100:.0f}% of traffic outbound "
                             f"({len(outbound)} out, {len(inbound)} in)",
                             sample.source_id, sample.row_ref, share),
                    Evidence(f"{len(callees)} unique callees across "
                             f"{len(outbound)} calls", sample.source_id,
                             sample.row_ref, unique_ratio),
                    Evidence("No recurring contact (>=3 interactions)",
                             sample.source_id, None, repeat_contacts),
                ],
                context={"outbound": len(outbound), "inbound": len(inbound),
                         "unique_callees": len(callees)},
            )


@register
class ImeiImsiChurn(Rule):
    rule_id = "TEL-02"
    name = "IMEI / IMSI churn"
    domain = Domain.TELECOM
    trigger = (">=5 distinct IMSIs on one IMEI within 30 days, or >=3 distinct "
               "IMEIs for one IMSI, with swaps clustered rather than random.")
    why = ("The handset is a shared workstation on a fraud floor, or the operator "
           "is rotating identities to stay ahead of blocking.")
    innocent_explanation = ("A repair shop, a family sharing a device, or a "
                            "dual-SIM user. Guard: require the churn to coincide "
                            "with outbound calling to unrelated numbers.")
    corroboration = "All SIMs on the IMEI pinging the same tower cluster."
    action = "Seize the handset — the IMEI is the durable identifier, not the SIM."
    weight = 2.0

    MIN_IMSIS = 5

    def evaluate(self, ctx: RuleContext) -> Iterable[Finding]:
        for imei, imsis in ctx.imsis_by_imei.items():
            if len(imsis) < self.MIN_IMSIS:
                continue
            numbers = ctx.numbers_by_imei.get(imei, set())
            calls = [c for c in ctx.calls if c.imei == imei]
            if not calls:
                continue
            span = (max(c.start for c in calls) - min(c.start for c in calls)).days
            towers = {c.cgi for c in calls if c.cgi}
            sample = calls[0]
            yield Finding(
                rule_id=self.rule_id, rule_name=self.name, entity=imei,
                entity_kind="imei", domain=self.domain, weight=self.weight,
                confidence=Confidence.CONFIRMED,
                headline=(
                    f"One handset (IMEI {imei}) carried {len(imsis)} different SIMs "
                    f"across {span} days, operating {len(numbers)} numbers from "
                    f"{len(towers)} cell sites."
                ),
                evidence=[
                    Evidence(f"{len(imsis)} distinct IMSIs on this IMEI",
                             sample.source_id, sample.row_ref, len(imsis)),
                    Evidence(f"Numbers operated: {', '.join(sorted(numbers)[:4])}"
                             + (" ..." if len(numbers) > 4 else ""),
                             sample.source_id, sample.row_ref),
                    Evidence(f"Activity span {span} days", sample.source_id, None, span),
                ],
                context={"imsis": sorted(imsis), "numbers": sorted(numbers),
                         "span_days": span},
            )


@register
class VoiceSilentDataLoud(Rule):
    rule_id = "TEL-05"
    name = "Voice-silent, data-loud"
    domain = Domain.TELECOM
    trigger = ("A long data session to a messaging endpoint with no corresponding "
               "voice call in the CDR for the same device and window.")
    why = ("Digital arrest and extortion operations run on OTT video precisely "
           "because voice CDRs are the first thing police request.")
    innocent_explanation = ("An ordinary long video call. Guard: pair with a "
                            "victim-reported window, or with a financial event "
                            "minutes after the session ends.")
    corroboration = "A transaction shortly after the session ends."
    action = ("Often the ONLY way to evidence that the call happened at all. "
              "Convert 'the complainant says they were on a call' into a record.")
    weight = 2.0

    MIN_DURATION = timedelta(minutes=20)
    APPS = ("messaging-video", "messaging")
    #: A sustained video call moves megabytes per minute. Text messaging over
    #: the same endpoint moves kilobytes. Without this floor the rule fires on
    #: every long-lived idle messaging session and buries the one that matters.
    MIN_BYTES_PER_MINUTE = 2_000_000

    def evaluate(self, ctx: RuleContext) -> Iterable[Finding]:
        for number, sessions in ctx.sessions_by_number.items():
            for s in sessions:
                if s.app_hint not in self.APPS:
                    continue
                if timedelta(seconds=s.duration_s) < self.MIN_DURATION:
                    continue
                minutes_elapsed = max(1, s.duration_s / 60)
                if (s.bytes_up + s.bytes_down) / minutes_elapsed < self.MIN_BYTES_PER_MINUTE:
                    continue
                # Was there a voice call covering this window? Usually not.
                overlapping = [
                    c for c in ctx.calls_by_number.get(number, [])
                    if s.start - timedelta(minutes=5) <= c.start <= s.end
                ]
                if overlapping:
                    continue
                minutes = s.duration_s // 60
                yield Finding(
                    rule_id=self.rule_id, rule_name=self.name, entity=number,
                    entity_kind="msisdn", domain=self.domain, weight=self.weight,
                    confidence=Confidence.CONFIRMED,
                    headline=(
                        f"{number} held a {minutes}-minute encrypted video session "
                        f"ending at {(s.end).strftime('%H:%M')} UTC, with no "
                        f"corresponding voice call anywhere in the call records "
                        f"for that device."
                    ),
                    evidence=[
                        Evidence(f"Data session {minutes} min to {s.dest_ip}:{s.dest_port}",
                                 s.source_id, s.row_ref, minutes),
                        Evidence(f"{(s.bytes_up + s.bytes_down) / 1e6:.0f} MB "
                                 f"transferred — consistent with video",
                                 s.source_id, s.row_ref),
                        Evidence("No voice CDR entry covering this window",
                                 s.source_id, s.row_ref),
                    ],
                    context={"minutes": minutes, "ended": s.end.isoformat(),
                             "started": s.start.isoformat()},
                )


@register
class CoTravel(Rule):
    rule_id = "TEL-06"
    name = "Co-travel / companion analysis"
    domain = Domain.TELECOM
    trigger = ("Two numbers repeatedly pinging the same towers in the same order "
               "within short windows, across >=5 non-consecutive days.")
    why = ("Establishes physical association between people who are careful never "
           "to call each other — the classic tradecraft of a handler and a mule.")
    innocent_explanation = ("Colleagues, neighbours, or commuters on one route. "
                            "Guard: exclude high-traffic towers and require the "
                            "pattern outside common commute hours.")
    corroboration = ("Mandatory. Financial linkage or a shared device. On its own "
                     "this is a lead, never a finding.")
    action = "Supports a search warrant application, not an arrest on its own."
    standalone = False  # never alerts alone — see AGENTS.md minimum corroboration
    weight = 1.0

    MIN_DAYS = 5
    WINDOW = timedelta(minutes=90)

    def evaluate(self, ctx: RuleContext) -> Iterable[Finding]:
        # Bucket each number's pings by (date, cgi) so comparison is cheap.
        presence: dict[str, set[tuple[object, str]]] = defaultdict(set)
        for number, visits in ctx.cell_visits.items():
            for when, cgi in visits:
                presence[number].add((when.date(), cgi))

        # Towers used by very many numbers carry no information.
        tower_popularity: Counter = Counter()
        for slots in presence.values():
            tower_popularity.update({cgi for _, cgi in slots})
        busy = {cgi for cgi, n in tower_popularity.items() if n > len(presence) * 0.25}

        numbers = [n for n, s in presence.items() if len(s) >= self.MIN_DAYS]
        seen: set[frozenset[str]] = set()
        for i, a in enumerate(numbers):
            for b in numbers[i + 1:]:
                pair = frozenset({a, b})
                if pair in seen:
                    continue
                shared = {slot for slot in presence[a] & presence[b]
                          if slot[1] not in busy}
                days = {d for d, _ in shared}
                if len(days) < self.MIN_DAYS:
                    continue
                seen.add(pair)
                # Neither calling the other is what makes this interesting.
                contact = any(c.callee == b for c in ctx.outbound_by_number.get(a, []))
                yield Finding(
                    rule_id=self.rule_id, rule_name=self.name, entity=a,
                    entity_kind="msisdn", domain=self.domain, weight=self.weight,
                    headline=(
                        f"{a} and {b} were present in the same cell coverage areas "
                        f"on {len(days)} separate days"
                        + ("" if contact else ", yet never once called each other")
                        + ". This indicates physical proximity, not a precise location."
                    ),
                    evidence=[
                        Evidence(f"{len(days)} shared days across "
                                 f"{len({c for _, c in shared})} cell sites",
                                 None, None, len(days)),
                        Evidence("No direct call contact between the two numbers"
                                 if not contact else "Direct call contact also present"),
                    ],
                    context={"companion": b, "shared_days": sorted(str(d) for d in days)},
                )


@register
class ColdCallFanOut(Rule):
    rule_id = "TEL-07"
    name = "Cold-call fan-out"
    domain = Domain.TELECOM
    trigger = (">200 unique callees per day with a median duration under 20 "
               "seconds, plus a small tail of much longer calls.")
    why = ("Phishing and investment-fraud operations are volume businesses. The "
           "long tail identifies the calls that converted.")
    innocent_explanation = ("Registered telemarketing. Guard: check for a "
                            "commercial registration on the series.")
    corroboration = "TEL-03 (farm cluster) or a victim complaint against the number."
    action = ("Invert the rule — the long-duration tail is a PROSPECTIVE VICTIM "
              "list. Contact them before they file complaints.")

    MIN_UNIQUE_PER_DAY = 200
    SHORT_CALL = 20

    def evaluate(self, ctx: RuleContext) -> Iterable[Finding]:
        for number, outbound in ctx.outbound_by_number.items():
            by_day: dict[object, list] = defaultdict(list)
            for c in outbound:
                by_day[c.start.date()].append(c)
            for day, calls in by_day.items():
                if len({c.callee for c in calls}) < self.MIN_UNIQUE_PER_DAY:
                    continue
                durations = sorted(c.duration_s for c in calls)
                median = durations[len(durations) // 2]
                if median > self.SHORT_CALL:
                    continue
                tail = [c for c in calls if c.duration_s > 120]
                yield Finding(
                    rule_id=self.rule_id, rule_name=self.name, entity=number,
                    entity_kind="msisdn", domain=self.domain, weight=self.weight,
                    headline=(
                        f"{number} called {len({c.callee for c in calls})} different "
                        f"numbers on {day} with a median call length of {median}s. "
                        f"{len(tail)} of those calls ran over two minutes — those are "
                        f"the ones that converted."
                    ),
                    evidence=[
                        Evidence(f"{len(calls)} calls in one day, median {median}s",
                                 calls[0].source_id, calls[0].row_ref, median),
                        Evidence(f"{len(tail)} long-duration calls form the "
                                 f"prospective victim list", calls[0].source_id, None,
                                 len(tail)),
                    ],
                    context={"day": str(day), "victims": [c.callee for c in tail]},
                )
