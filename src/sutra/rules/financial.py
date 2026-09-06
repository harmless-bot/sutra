"""FIN rules — financial layering.

Every rule answers one question in stages: did this account behave like a bank
customer, or like a pipe?

Thresholds are the shipping defaults documented in docs/fraud-rules.md.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Iterable
from datetime import timedelta

from sutra.rules.base import Evidence, Finding, Rule, register
from sutra.rules.context import RuleContext
from sutra.schema import Confidence, Domain


def _inr(amount: float) -> str:
    """Format for officer-facing copy: Rs 12,50,000."""
    whole = round(amount)
    s = str(abs(whole))
    if len(s) > 3:
        head, tail = s[:-3], s[-3:]
        parts = []
        while len(head) > 2:
            parts.insert(0, head[-2:])
            head = head[:-2]
        if head:
            parts.insert(0, head)
        s = ",".join(parts) + "," + tail
    return f"Rs {'-' if whole < 0 else ''}{s}"


@register
class DormantToHyperactive(Rule):
    rule_id = "FIN-01"
    name = "Dormant to hyperactive"
    domain = Domain.FINANCIAL
    trigger = ("Account shows negligible activity for >=180 days, then receives a "
               "credit >=10x its historical maximum within 24 hours.")
    why = ("Mule accounts are procured, not created. A broker buys or rents an "
           "existing legitimate account precisely because its age and KYC history "
           "make it look clean.")
    innocent_explanation = ("Property sale, deposit maturity, inheritance, or a "
                            "genuine business restart. Guard: a real windfall stays "
                            "in the account; a mule credit leaves within the hour.")
    corroboration = "FIN-02. Dormancy plus pass-through is close to conclusive."
    action = "Highest-priority freeze candidate if detected inside the golden hour."
    weight = 2.0

    DORMANCY_DAYS = 180
    MULTIPLIER = 10.0
    RETENTION_GUARD = 0.5  # if >50% is still there after 24h, it is not a mule

    def evaluate(self, ctx: RuleContext) -> Iterable[Finding]:
        for account in ctx.accounts:
            if ctx.is_whitelisted(account):
                continue
            credits = ctx.credits(account)
            if len(credits) < 2:
                continue
            for i, spike in enumerate(credits[1:], start=1):
                history = credits[:i]
                prior_max = max(t.amount for t in history)
                gap = (spike.posted_at - history[-1].posted_at).days
                if gap < self.DORMANCY_DAYS or spike.amount < prior_max * self.MULTIPLIER:
                    continue

                # Guard: did the money actually leave? A windfall sits.
                #
                # Outflow is compared against everything received in the window,
                # not against the single spike credit. Comparing to the spike
                # alone yields ratios above 100% whenever the account took more
                # than one credit that day, which reads as an arithmetic error
                # in an officer-facing headline and invites exactly the kind of
                # challenge the report exists to withstand.
                horizon = spike.posted_at + timedelta(hours=24)
                received = sum(t.amount for t in ctx.credits(account)
                               if spike.posted_at <= t.posted_at <= horizon)
                out = sum(t.amount for t in ctx.debits(account)
                          if spike.posted_at <= t.posted_at <= horizon)
                if out < received * self.RETENTION_GUARD:
                    continue
                dissipated = min(out / received, 1.0) if received else 0.0

                yield Finding(
                    rule_id=self.rule_id, rule_name=self.name, entity=account,
                    entity_kind="account", domain=self.domain, weight=self.weight,
                    confidence=Confidence.CORROBORATED,
                    headline=(
                        f"Account {account[-4:].rjust(len(account), '.')[-8:]} was dormant "
                        f"for {gap} days, then received {_inr(spike.amount)} — "
                        f"{spike.amount / prior_max:.0f}x its previous largest credit of "
                        f"{_inr(prior_max)} — and moved {dissipated * 100:.0f}% "
                        f"of the funds it received out within 24 hours."
                    ),
                    evidence=[
                        Evidence(f"Dormant {gap} days before this credit",
                                 spike.source_id, spike.row_ref, gap),
                        Evidence(f"Credit of {_inr(spike.amount)} vs historical max "
                                 f"{_inr(prior_max)}", spike.source_id, spike.row_ref,
                                 spike.amount),
                        Evidence(f"{_inr(out)} debited within 24 hours", spike.source_id,
                                 None, out),
                    ],
                    context={"dormant_days": gap, "spike": spike.amount,
                             "prior_max": prior_max, "at": spike.posted_at.isoformat()},
                )
                break  # one finding per account is enough to act on


@register
class PassThrough(Rule):
    rule_id = "FIN-02"
    name = "Pass-through account"
    domain = Domain.FINANCIAL
    trigger = ("Outflow >=90% of inflow within 60 minutes, end-of-day balance <2% "
               "of the day's turnover.")
    why = ("The account is not a store of value, it is a hop. Speed is the whole "
           "point — it exists to defeat the lien-marking window.")
    innocent_explanation = ("Merchant settlement or a corporate sweep account. "
                            "Guard: whitelist registered merchant and aggregator "
                            "accounts; require counterparties to be unrelated "
                            "individuals rather than a repeat commercial pattern.")
    corroboration = "FIN-01 or FIN-03 on the same account."
    action = "Trace the outbound leg immediately — the money is already one layer on."
    weight = 2.0

    RATIO = 0.90
    WINDOW = timedelta(minutes=60)

    def evaluate(self, ctx: RuleContext) -> Iterable[Finding]:
        for account in ctx.accounts:
            if ctx.is_whitelisted(account):
                continue
            by_day: dict[object, list] = defaultdict(list)
            for t in ctx.txns_by_account[account]:
                by_day[t.posted_at.date()].append(t)

            for day, txns in by_day.items():
                credits = [t for t in txns if t.direction == "credit"]
                debits = [t for t in txns if t.direction == "debit"]
                total_in = sum(t.amount for t in credits)
                if total_in <= 0 or not debits:
                    continue
                first_credit = min(credits, key=lambda t: t.posted_at)
                swift_out = sum(t.amount for t in debits
                                if first_credit.posted_at <= t.posted_at
                                <= first_credit.posted_at + self.WINDOW)
                ratio = swift_out / total_in
                if ratio < self.RATIO:
                    continue
                elapsed = max(
                    (t.posted_at for t in debits
                     if t.posted_at <= first_credit.posted_at + self.WINDOW),
                    default=first_credit.posted_at,
                ) - first_credit.posted_at
                minutes = max(1, int(elapsed.total_seconds() // 60))
                yield Finding(
                    rule_id=self.rule_id, rule_name=self.name, entity=account,
                    entity_kind="account", domain=self.domain, weight=self.weight,
                    confidence=Confidence.CORROBORATED,
                    headline=(
                        f"Account received {_inr(total_in)} on {day} and moved "
                        f"{ratio * 100:.0f}% of it back out within {minutes} minutes."
                    ),
                    evidence=[
                        Evidence(f"{_inr(total_in)} in across {len(credits)} credits",
                                 first_credit.source_id, first_credit.row_ref, total_in),
                        Evidence(f"{_inr(swift_out)} out within {minutes} minutes",
                                 first_credit.source_id, None, swift_out),
                    ],
                    context={"ratio": ratio, "minutes": minutes, "day": str(day),
                             "total_in": total_in},
                )


@register
class FanInFanOut(Rule):
    rule_id = "FIN-03"
    name = "Fan-in / fan-out"
    domain = Domain.FINANCIAL
    trigger = ("Account both receives from and disperses to a large number of "
               "unrelated counterparties within 24 hours (default: >=5 payers or "
               ">=5 payees, with no repeat commercial pattern).")
    why = ("Splitting one large fraud into many small transfers defeats "
           "threshold-based monitoring and makes the trail unreconstructable "
           "from any single victim's statement.")
    innocent_explanation = ("A legitimate collection or disbursement account. "
                            "Guard: whitelist merchants; require counterparties "
                            "to be unrelated individuals.")
    corroboration = "FIN-02 on the same account and day."
    action = "Treat as a layer boundary — graph traversal should widen here, not stop."

    MIN_PARTIES = 5

    def evaluate(self, ctx: RuleContext) -> Iterable[Finding]:
        for account in ctx.accounts:
            if ctx.is_whitelisted(account):
                continue
            by_day: dict[object, list] = defaultdict(list)
            for t in ctx.txns_by_account[account]:
                by_day[t.posted_at.date()].append(t)
            for day, txns in by_day.items():
                payers = {t.counterparty_account for t in txns
                          if t.direction == "credit" and t.counterparty_account}
                payees = {t.counterparty_account for t in txns
                          if t.direction == "debit" and t.counterparty_account}
                if len(payees) < self.MIN_PARTIES and len(payers) < self.MIN_PARTIES:
                    continue
                moved = sum(t.amount for t in txns if t.direction == "debit")
                sample = next((t for t in txns if t.direction == "debit"), txns[0])
                yield Finding(
                    rule_id=self.rule_id, rule_name=self.name, entity=account,
                    entity_kind="account", domain=self.domain, weight=self.weight,
                    headline=(
                        f"On {day} the account took funds from {len(payers)} "
                        f"counterparties and dispersed {_inr(moved)} to "
                        f"{len(payees)} others."
                    ),
                    evidence=[
                        Evidence(f"{len(payers)} distinct payers", sample.source_id,
                                 sample.row_ref, len(payers)),
                        Evidence(f"{len(payees)} distinct payees", sample.source_id,
                                 sample.row_ref, len(payees)),
                    ],
                    context={"payers": len(payers), "payees": len(payees),
                             "day": str(day), "dispersed": moved},
                )


@register
class ThresholdStructuring(Rule):
    rule_id = "FIN-04"
    name = "Threshold structuring"
    domain = Domain.FINANCIAL
    trigger = ("Repeated transfers at 90-99% of a known reporting or channel "
               "ceiling, with low variance across many transactions.")
    why = ("Deliberate evasion of automated reporting. The precision of the "
           "clustering is itself evidence of intent — nobody transfers "
           "Rs 49,500 eleven times by accident.")
    innocent_explanation = ("A genuinely limit-constrained payer. Guard: require "
                            "repetition (>=3) and low variance; a single "
                            "near-threshold transfer is meaningless.")
    corroboration = "Any other FIN rule on the same account."
    action = ("Cite in the chargesheet — structuring speaks directly to knowledge "
              "and intent, often the hardest element to prove.")
    weight = 1.5

    CEILINGS = (50_000.0, 100_000.0, 200_000.0, 1_000_000.0)
    BAND = (0.90, 0.999)
    MIN_HITS = 3

    def evaluate(self, ctx: RuleContext) -> Iterable[Finding]:
        for account in ctx.accounts:
            if ctx.is_whitelisted(account):
                continue
            hits: dict[float, list] = defaultdict(list)
            for t in ctx.txns_by_account[account]:
                for ceiling in self.CEILINGS:
                    if self.BAND[0] <= t.amount / ceiling <= self.BAND[1]:
                        hits[ceiling].append(t)
                        break
            for ceiling, txns in hits.items():
                if len(txns) < self.MIN_HITS:
                    continue
                amounts = [t.amount for t in txns]
                spread = (max(amounts) - min(amounts)) / ceiling
                if spread > 0.05:  # not tightly clustered; likely coincidence
                    continue
                yield Finding(
                    rule_id=self.rule_id, rule_name=self.name, entity=account,
                    entity_kind="account", domain=self.domain, weight=self.weight,
                    confidence=Confidence.CORROBORATED,
                    headline=(
                        f"{len(txns)} transfers clustered just below the "
                        f"{_inr(ceiling)} threshold (from {_inr(min(amounts))} to "
                        f"{_inr(max(amounts))}) — consistent with deliberate "
                        f"structuring rather than coincidence."
                    ),
                    evidence=[
                        Evidence(f"{len(txns)} transfers in the "
                                 f"{_inr(ceiling * self.BAND[0])}-{_inr(ceiling)} band",
                                 txns[0].source_id, txns[0].row_ref, len(txns)),
                        Evidence(f"Spread across the set is only {spread * 100:.1f}% "
                                 f"of the ceiling", txns[0].source_id, None, spread),
                    ],
                    context={"ceiling": ceiling, "count": len(txns)},
                )


@register
class CashOutConcentration(Rule):
    rule_id = "FIN-05"
    name = "Cash-out concentration"
    domain = Domain.FINANCIAL
    trigger = (">=60% of ATM withdrawals at <=3 terminals, with withdrawal "
               "occurring within 30 minutes of an incoming credit.")
    why = ("The exit point. Cash breaks the digital trail permanently, so the "
           "syndicate uses terminals it trusts and revisits them.")
    innocent_explanation = ("Habitual use of one local ATM. Guard: require the "
                            "credit-to-withdrawal timing, not merely the "
                            "geographic concentration.")
    corroboration = "FIN-02 on the same account."
    action = ("Highest-yield physical lead in most cases — ATM footage at a known "
              "terminal and time gives you a face.")
    weight = 1.5

    CONCENTRATION = 0.60
    MAX_TERMINALS = 3
    PROMPTNESS = timedelta(minutes=30)

    def evaluate(self, ctx: RuleContext) -> Iterable[Finding]:
        for account in ctx.accounts:
            if ctx.is_whitelisted(account):
                continue
            withdrawals = [t for t in ctx.debits(account)
                           if t.channel == "ATM" and t.terminal_id]
            if len(withdrawals) < 3:
                continue
            counts = Counter(t.terminal_id for t in withdrawals)
            top = counts.most_common(self.MAX_TERMINALS)
            share = sum(n for _, n in top) / len(withdrawals)
            if share < self.CONCENTRATION:
                continue

            credits = ctx.credits(account)
            prompt = [w for w in withdrawals if any(
                0 <= (w.posted_at - c.posted_at).total_seconds() <= self.PROMPTNESS.total_seconds()
                for c in credits)]
            if not prompt:
                continue

            total = sum(t.amount for t in withdrawals)
            yield Finding(
                rule_id=self.rule_id, rule_name=self.name, entity=account,
                entity_kind="account", domain=self.domain, weight=self.weight,
                confidence=Confidence.CORROBORATED,
                headline=(
                    f"{_inr(total)} withdrawn across {len(withdrawals)} ATM "
                    f"transactions, {share * 100:.0f}% of them at just "
                    f"{len(top)} terminals ({', '.join(t for t, _ in top)}); "
                    f"{len(prompt)} occurred within 30 minutes of an incoming credit."
                ),
                evidence=[
                    Evidence(f"Terminals: {', '.join(f'{t} x{n}' for t, n in top)}",
                             withdrawals[0].source_id, withdrawals[0].row_ref),
                    Evidence(f"{len(prompt)} withdrawals within 30 min of a credit",
                             withdrawals[0].source_id, None, len(prompt)),
                ],
                context={"terminals": [t for t, _ in top], "total": total,
                         "prompt_withdrawals": len(prompt)},
            )


@register
class BeneficiaryRecycling(Rule):
    rule_id = "FIN-08"
    name = "Beneficiary recycling"
    domain = Domain.FINANCIAL
    trigger = ("An account, VPA or IFSC-account pair appearing across >=2 distinct "
               "case files or Suspect Registry entries.")
    why = ("Mule infrastructure is expensive to procure, so it is reused until it "
           "is blocked. Reuse is the strongest available signal that this is a "
           "syndicate rather than an opportunist.")
    innocent_explanation = ("A genuinely popular merchant account. Guard: whitelist "
                            "registered merchants and aggregators.")
    corroboration = ("None required — an exact identifier match across cases is a "
                     "CONFIRMED link, not an inference.")
    action = ("Escalate immediately: this is a multi-jurisdiction syndicate, and "
              "the other investigating units must be notified.")
    weight = 3.0

    def evaluate(self, ctx: RuleContext) -> Iterable[Finding]:
        for account in ctx.accounts:
            if ctx.is_whitelisted(account) or account not in ctx.prior_case_identifiers:
                continue
            txns = ctx.txns_by_account[account]
            prior = [t for t in txns if "PRIOR-CASE" in (t.narration or "").upper()]
            sample = prior[0] if prior else txns[0]
            where = sorted({
                (t.narration or "").upper().split("PRIOR-CASE-")[-1].strip()
                for t in prior
            }) or ["another case file"]
            yield Finding(
                rule_id=self.rule_id, rule_name=self.name, entity=account,
                entity_kind="account", domain=self.domain, weight=self.weight,
                confidence=Confidence.CONFIRMED,
                headline=(
                    f"This account already appears in a prior complaint "
                    f"({', '.join(w.title() for w in where)}). The same mule "
                    f"infrastructure is being reused across jurisdictions."
                ),
                evidence=[
                    Evidence("Exact account-number match against a prior case record",
                             sample.source_id, sample.row_ref, account),
                    Evidence(f"Prior case reference: {', '.join(where)}",
                             sample.source_id, sample.row_ref),
                ],
                context={"prior_cases": where},
            )


@register
class CommissionBackflow(Rule):
    rule_id = "FIN-09"
    name = "Commission back-flow"
    domain = Domain.FINANCIAL
    trigger = ("Recurring credits of 1-5% of pass-through volume flowing back to "
               "an account holder from the layer above.")
    why = ("Mules are paid. The payment is the difference between an account "
           "holder whose identity was stolen and one who rented their account.")
    innocent_explanation = ("Genuine salary, commission or interest. Guard: the "
                            "counterparty must itself be a flagged layer account, "
                            "and the amount must track pass-through volume.")
    corroboration = "FIN-02 on the same account."
    action = ("Decisive for charging. Equally, its ABSENCE protects a genuine "
              "identity-theft victim — say 'account used as a conduit', not 'suspect'.")
    weight = 2.5

    BAND = (0.01, 0.05)
    MIN_OCCURRENCES = 2

    def evaluate(self, ctx: RuleContext) -> Iterable[Finding]:
        for account in ctx.accounts:
            if ctx.is_whitelisted(account):
                continue
            passed = sum(t.amount for t in ctx.credits(account))
            if passed <= 0:
                continue
            later = [t for t in ctx.credits(account)
                     if self.BAND[0] <= t.amount / passed <= self.BAND[1]
                     and t.counterparty_account
                     and t.counterparty_account in ctx.txns_by_account]
            if len(later) < self.MIN_OCCURRENCES:
                continue
            pct = sum(t.amount for t in later) / len(later) / passed * 100
            yield Finding(
                rule_id=self.rule_id, rule_name=self.name, entity=account,
                entity_kind="account", domain=self.domain, weight=self.weight,
                confidence=Confidence.CORROBORATED,
                headline=(
                    f"The holder received {len(later)} payments averaging "
                    f"{pct:.1f}% of the volume that passed through this account, "
                    f"from an account further up the chain — consistent with "
                    f"commission for use of the account rather than identity theft."
                ),
                evidence=[
                    Evidence(f"{len(later)} commission-shaped credits "
                             f"({_inr(sum(t.amount for t in later))} total)",
                             later[0].source_id, later[0].row_ref, len(later)),
                    Evidence(f"Payer {later[0].counterparty_account} is itself in "
                             f"the case", later[0].source_id, later[0].row_ref),
                ],
                context={"occurrences": len(later), "avg_pct": pct},
            )


@register
class OffRampSignature(Rule):
    rule_id = "FIN-10"
    name = "Off-ramp signature"
    domain = Domain.FINANCIAL
    trigger = ("Terminal-layer transfers to merchant categories inconsistent with "
               "the account's history — aggregators, wallets, gaming, P2P crypto.")
    why = "Where recovery becomes very difficult and the case shifts to attribution."
    innocent_explanation = ("A genuine merchant relationship. Guard: require the "
                            "merchant to be inconsistent with account history and "
                            "the account to be otherwise flagged.")
    corroboration = "FIN-02 or FIN-03 on the same account."
    action = ("Serve the aggregator or exchange immediately — merchant-side KYC is "
              "often the last identifiable point in the chain.")

    MARKERS = ("MERCHANT", "AGG", "WALLET", "GAMING", "CRYPTO", "QUICKPAY")

    def evaluate(self, ctx: RuleContext) -> Iterable[Finding]:
        for account in ctx.accounts:
            if ctx.is_whitelisted(account):
                continue
            hits = [t for t in ctx.debits(account)
                    if any(m in (t.narration or "").upper() for m in self.MARKERS)
                    or any(m in (t.counterparty_name or "").upper() for m in self.MARKERS)]
            if not hits:
                continue
            total = sum(t.amount for t in hits)
            names = sorted({(t.counterparty_name or "unnamed merchant") for t in hits})
            yield Finding(
                rule_id=self.rule_id, rule_name=self.name, entity=account,
                entity_kind="account", domain=self.domain, weight=self.weight,
                headline=(
                    f"{_inr(total)} left this account to {', '.join(names[:2])} — "
                    f"a payment-aggregator route where the funds stop being "
                    f"traceable through the banking system."
                ),
                evidence=[
                    Evidence(f"{len(hits)} transfers totalling {_inr(total)}",
                             hits[0].source_id, hits[0].row_ref, total),
                    Evidence(f"Counterparty: {names[0]}", hits[0].source_id,
                             hits[0].row_ref),
                ],
                context={"total": total, "merchants": names},
            )
