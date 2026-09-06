"""The authored crime narrative for the SUTRA demo corpus.

AGENTS.md is explicit that random data makes zero rules fire. This module
therefore *stages a crime* — a specific, internally consistent sequence of
telecom, financial and social events — and buries it in a much larger body of
ordinary behaviour. The pipeline's job is to rediscover it.

Nothing here is hardcoded into the detection path: the generator emits records,
the rule engine reads records, and the two share no state beyond the canonical
schema. If a rule stops firing after a refactor, that is a real regression.

The case
--------
A Pune manufacturing company's accounts head is subjected to a 47-minute
"digital arrest" video call and transfers Rs 50,00,000 in eleven tranches to
four Ludhiana current accounts. Those accounts disperse within minutes into a
second layer, which converges on two aggregators and exits through ATM
withdrawals and a payment-aggregator merchant.

Planted structure, and the rule each element exists to trigger:

  TEL-01  burner handset: recent SIM, all-outbound, no recurring contacts
  TEL-02  one IMEI carrying five IMSIs across three weeks
  TEL-05  long OTT data session with no corresponding CDR voice call
  TEL-06  broker and mule-holder pinging the same towers on nine days
  TEL-08  handler operating on a South-East Asia shift pattern
  FIN-01  layer-1 accounts dormant 11 months, then a 10x credit
  FIN-02  94% of each credit leaves within nine minutes
  FIN-03  fan-out from each layer-1 account into six payees
  FIN-04  tranches structured just under Rs 50,000
  FIN-05  cash-out concentrated on three Ludhiana ATMs
  FIN-06  layer-2 accounts sharing a registered mobile and address
  FIN-08  two layer-2 accounts also present in prior Telangana/Rajasthan cases
  FIN-09  3% commission flowing back from the aggregator to mule holders
  SOC-01  channel broadcast within minutes of each transaction cluster
  SOC-04  mule-recruitment posts naming the broker's contact number
"""

from __future__ import annotations

import random
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

from faker import Faker

from sutra.schema import CallRecord, DataSession, SocialEvent, Transaction
from sutra.synth.identifiers import (
    CELL_SITES,
    make_account_number,
    make_ifsc,
    make_imei,
    make_imsi,
    make_msisdn,
    make_utr,
    make_vpa,
    sites_in,
)

SEED = 20260814  # fixed: the demo must be byte-identical run to run

# Anchor: the fraud occurs on 14 Aug 2026. IST is UTC+5:30, so 09:17 IST is
# 03:47 UTC. All canonical records are UTC; exporters render back to local.
IST = timedelta(hours=5, minutes=30)
FRAUD_DAY = datetime(2026, 8, 14, tzinfo=UTC)


def ist(day: datetime, hh: int, mm: int, ss: int = 0) -> datetime:
    """Build a UTC timestamp from an IST wall-clock time on `day`."""
    return day.replace(hour=0, minute=0, second=0) + timedelta(hours=hh, minutes=mm, seconds=ss) - IST


# --- entities --------------------------------------------------------------


@dataclass
class Person:
    name: str
    msisdn: str
    city: str
    role: str
    address: str = ""


@dataclass
class Device:
    imei: str
    label: str
    imsis: list[str] = field(default_factory=list)


@dataclass
class Account:
    number: str
    ifsc: str
    holder: str
    bank: str
    city: str
    layer: int  # 0 victim, 1..3 mule layers, 9 aggregator
    opened: datetime | None = None
    dormant_since: datetime | None = None
    registered_msisdn: str | None = None
    address: str = ""


@dataclass
class Corpus:
    """Everything the generator produces, in canonical form."""

    calls: list[CallRecord] = field(default_factory=list)
    sessions: list[DataSession] = field(default_factory=list)
    transactions: list[Transaction] = field(default_factory=list)
    social: list[SocialEvent] = field(default_factory=list)
    persons: list[Person] = field(default_factory=list)
    devices: list[Device] = field(default_factory=list)
    accounts: list[Account] = field(default_factory=list)

    def counts(self) -> dict[str, int]:
        return {
            "calls": len(self.calls),
            "data_sessions": len(self.sessions),
            "transactions": len(self.transactions),
            "social_events": len(self.social),
            "persons": len(self.persons),
            "accounts": len(self.accounts),
        }


class NarrativeBuilder:
    """Stages the case, then buries it in ordinary behaviour."""

    def __init__(self, seed: int = SEED) -> None:
        self.rng = random.Random(seed)
        self.fake = Faker("en_IN")
        self.fake.seed_instance(seed)
        self.c = Corpus()
        self._row = 0

    def _ref(self) -> int:
        self._row += 1
        return self._row

    # -- construction of the cast -------------------------------------------

    def build(self) -> Corpus:
        self._cast()
        self._background_population()
        self._burner_behaviour()
        self._the_call()
        self._the_transfers()
        self._layer_two_dispersal()
        self._cash_out()
        self._commission_backflow()
        self._broker_coordination()
        self._broker_co_travel()
        self._social_activity()
        self._cross_state_reuse()
        return self.c

    def _cast(self) -> None:
        rng = self.rng
        f = self.fake

        # Victim — Pune, corporate accounts head.
        self.victim = Person(f.name(), make_msisdn(rng), "Pune", "victim")
        self.victim_account = Account(
            make_account_number(rng), make_ifsc(rng),
            "Deshmukh Precision Components Pvt Ltd", "SYNBANK", "Pune", layer=0,
            registered_msisdn=self.victim.msisdn,
        )

        # Extortionist — operates the burner from Ludhiana.
        self.extortionist = Person(f.name(), make_msisdn(rng), "Ludhiana", "extortionist")
        self.burner = Device(make_imei(rng), "BURNER_A",
                             imsis=[make_imsi(rng) for _ in range(5)])
        self.burner_msisdns = [make_msisdn(rng) for _ in range(5)]

        # Handler — offshore, South-East Asia shift (TEL-08).
        self.handler = Person(f.name(), make_msisdn(rng), "Ludhiana", "handler")

        # Broker — never contacts the victim; the centrality target.
        self.broker = Person(f.name(), make_msisdn(rng), "Ludhiana", "broker")

        # Layer 1: four dormant Ludhiana current accounts (FIN-01).
        self.layer1: list[Account] = []
        for _ in range(4):
            holder = f.name()
            self.layer1.append(Account(
                make_account_number(rng), make_ifsc(rng), holder, "SYNBANK", "Ludhiana",
                layer=1,
                opened=FRAUD_DAY - timedelta(days=rng.randint(900, 1800)),
                dormant_since=FRAUD_DAY - timedelta(days=rng.randint(300, 380)),
                registered_msisdn=make_msisdn(rng),
                address=f.address().replace("\n", ", "),
            ))

        # Layer 2: six payees per layer-1 account. Two clusters deliberately
        # share a registered mobile and address (FIN-06).
        self.layer2: list[Account] = []
        shared_msisdn = make_msisdn(rng)
        shared_address = f.address().replace("\n", ", ")
        for i, _parent in enumerate(self.layer1):
            for j in range(6):
                shares = i == 0 and j < 3
                self.layer2.append(Account(
                    make_account_number(rng), make_ifsc(rng), f.name(), "SYNBANK",
                    "Ludhiana", layer=2,
                    opened=FRAUD_DAY - timedelta(days=rng.randint(20, 60)),
                    registered_msisdn=shared_msisdn if shares else make_msisdn(rng),
                    address=shared_address if shares else f.address().replace("\n", ", "),
                ))

        # Two aggregators where the money pools.
        self.aggregators = [
            Account(make_account_number(rng), make_ifsc(rng), f.name(), "SYNBANK",
                    "Ludhiana", layer=9, registered_msisdn=make_msisdn(rng))
            for _ in range(2)
        ]

        self.c.persons += [self.victim, self.extortionist, self.handler, self.broker]
        self.c.devices.append(self.burner)
        self.c.accounts += [self.victim_account, *self.layer1, *self.layer2, *self.aggregators]

    # -- ordinary behaviour, so the rules must discriminate -----------------

    def _background_population(self, n: int = 600) -> None:
        """Legitimate subscribers and accounts producing normal traffic.

        Without this the corpus is all signal and every rule trivially fires.
        These people call each other repeatedly, receive salaries, and keep
        balances — precisely the behaviour the guards must not flag.
        """
        rng, f = self.rng, self.fake
        people = [Person(f.name(), make_msisdn(rng), rng.choice(["Chandigarh", "Ludhiana", "Pune"]),
                         "background") for _ in range(n)]
        self.c.persons += people

        for p in people[:200]:
            circle = rng.sample(people, k=rng.randint(3, 7))
            for day_offset in range(-45, 1):
                if rng.random() > 0.45:
                    continue
                for peer in rng.sample(circle, k=min(len(circle), rng.randint(1, 3))):
                    if peer.msisdn == p.msisdn:
                        continue
                    day = FRAUD_DAY + timedelta(days=day_offset)
                    site = rng.choice(sites_in(p.city))
                    start = ist(day, rng.randint(8, 21), rng.randint(0, 59), rng.randint(0, 59))
                    self.c.calls.append(CallRecord(
                        source_id="pending", row_ref=self._ref(),
                        caller=p.msisdn, callee=peer.msisdn, start=start,
                        duration_s=rng.randint(20, 900), direction="out",
                        cgi=site.cgi, latitude=site.latitude, longitude=site.longitude,
                    ))
                    # Real relationships are reciprocal — the burner's are not.
                    if rng.random() < 0.6:
                        self.c.calls.append(CallRecord(
                            source_id="pending", row_ref=self._ref(),
                            caller=peer.msisdn, callee=p.msisdn,
                            start=start + timedelta(hours=rng.randint(1, 30)),
                            duration_s=rng.randint(20, 700), direction="in",
                            cgi=site.cgi, latitude=site.latitude, longitude=site.longitude,
                        ))

        # Ordinary salaried accounts: monthly credit, balance retained.
        for p in people[:120]:
            acct = Account(make_account_number(rng), make_ifsc(rng), p.name, "SYNBANK",
                           p.city, layer=-1, registered_msisdn=p.msisdn)
            self.c.accounts.append(acct)
            balance = rng.uniform(20_000, 300_000)
            for month in (6, 7, 8):
                pay = round(rng.uniform(35_000, 120_000), 2)
                balance += pay
                self.c.transactions.append(Transaction(
                    source_id="pending", row_ref=self._ref(), account=acct.number,
                    ifsc=acct.ifsc, posted_at=ist(datetime(2026, month, 1, tzinfo=UTC), 11, 0),
                    amount=pay, direction="credit", balance_after=round(balance, 2),
                    channel="NEFT", narration="SALARY CREDIT", utr=make_utr(rng),
                ))
                for _ in range(rng.randint(4, 12)):
                    spend = round(rng.uniform(200, 9_000), 2)
                    balance -= spend
                    self.c.transactions.append(Transaction(
                        source_id="pending", row_ref=self._ref(), account=acct.number,
                        ifsc=acct.ifsc,
                        posted_at=ist(datetime(2026, month, rng.randint(2, 27), tzinfo=UTC),
                                      rng.randint(9, 21), rng.randint(0, 59)),
                        amount=spend, direction="debit", balance_after=round(balance, 2),
                        channel=rng.choice(["UPI", "POS", "ATM"]), narration="PURCHASE",
                        utr=make_utr(rng),
                    ))

    # -- the burner ---------------------------------------------------------

    def _burner_behaviour(self) -> None:
        """TEL-01 and TEL-02: recent SIMs, all outbound, five IMSIs, one IMEI."""
        rng = self.rng
        ldh = sites_in("Ludhiana")
        # Five SIMs rotated through one handset over three weeks.
        for idx, (imsi, msisdn) in enumerate(zip(self.burner.imsis, self.burner_msisdns, strict=True)):
            window_start = FRAUD_DAY - timedelta(days=21 - idx * 4)
            for day_offset in range(4):
                day = window_start + timedelta(days=day_offset)
                site = rng.choice(ldh)
                # Purely outbound, to numbers never called twice.
                for _ in range(rng.randint(12, 25)):
                    self.c.calls.append(CallRecord(
                        source_id="pending", row_ref=self._ref(),
                        caller=msisdn, callee=make_msisdn(rng),
                        start=ist(day, rng.randint(10, 19), rng.randint(0, 59), rng.randint(0, 59)),
                        duration_s=rng.randint(8, 45), direction="out",
                        imei=self.burner.imei, imsi=imsi,
                        cgi=site.cgi, latitude=site.latitude, longitude=site.longitude,
                    ))

    def _the_call(self) -> None:
        """TEL-05: a 47-minute OTT session with the victim, invisible to the CDR."""
        rng = self.rng
        site = CELL_SITES["LDH_CIVIL_LINES"]
        vic_site = CELL_SITES["PUN_SHIVAJINAGAR"]
        start = ist(FRAUD_DAY, 9, 17)
        end = ist(FRAUD_DAY, 10, 4)

        # Extortionist side — long session to a messaging endpoint.
        self.c.sessions.append(DataSession(
            source_id="pending", row_ref=self._ref(),
            msisdn=self.burner_msisdns[-1], start=start, end=end,
            private_ip="10.84.19.203", nat_ip="203.0.113.44",
            dest_ip="198.51.100.77", dest_port=443,
            bytes_up=412_889_301, bytes_down=388_120_774,
            imei=self.burner.imei, cgi=site.cgi, app_hint="messaging-video",
        ))
        # Victim side — the mirror session, from Pune.
        self.c.sessions.append(DataSession(
            source_id="pending", row_ref=self._ref(),
            msisdn=self.victim.msisdn, start=start, end=end,
            private_ip="10.12.44.9", nat_ip="203.0.113.91",
            dest_ip="198.51.100.77", dest_port=443,
            bytes_up=377_004_112, bytes_down=401_882_665,
            cgi=vic_site.cgi, app_hint="messaging-video",
        ))
        # The net-banking login at 10:05 — one minute after the call ends.
        self.c.sessions.append(DataSession(
            source_id="pending", row_ref=self._ref(),
            msisdn=self.victim.msisdn, start=ist(FRAUD_DAY, 10, 5),
            end=ist(FRAUD_DAY, 10, 52),
            private_ip="10.12.44.9", nat_ip="203.0.113.91",
            dest_ip="198.51.100.21", dest_port=443,
            bytes_up=884_112, bytes_down=2_004_551,
            cgi=vic_site.cgi, app_hint="net-banking",
        ))
        # Handler on a South-East Asia shift (TEL-08).
        for day_offset in range(-30, 1):
            day = FRAUD_DAY + timedelta(days=day_offset)
            if day.weekday() == 1:  # rest day is Tuesday, not Sunday
                continue
            for _ in range(rng.randint(3, 8)):
                # 09:00-19:00 ICT == 07:30-17:30 IST, but logged from abroad.
                self.c.sessions.append(DataSession(
                    source_id="pending", row_ref=self._ref(),
                    msisdn=self.handler.msisdn,
                    start=ist(day, rng.randint(7, 17), rng.randint(0, 59)),
                    end=ist(day, rng.randint(7, 17), rng.randint(0, 59)) + timedelta(minutes=rng.randint(5, 90)),
                    private_ip="10.99.4.12", nat_ip="198.51.100.203",
                    dest_ip="198.51.100.77", dest_port=443,
                    bytes_up=rng.randint(10_000, 900_000),
                    bytes_down=rng.randint(10_000, 900_000),
                    app_hint="messaging",
                ))

    # -- the money ----------------------------------------------------------

    def _the_transfers(self) -> None:
        """Rs 50,00,000 out in eleven tranches, structured under Rs 50,000
        for the small ones (FIN-04), into four dormant accounts (FIN-01)."""
        rng = self.rng
        balance = 7_400_000.0
        # Four large tranches plus seven structured ones.
        plan: list[tuple[Account, float, int, int]] = []
        big = [1_250_000, 1_250_000, 1_100_000, 900_000]
        for i, amt in enumerate(big):
            plan.append((self.layer1[i], float(amt), 10, 7 + i * 4))
        for k in range(7):
            plan.append((self.layer1[k % 4], float(rng.choice([49_500, 49_800, 49_000])),
                         10 + (k // 3), 25 + k * 5))

        self.first_transfer_at = ist(FRAUD_DAY, 10, 7)
        for acct, amount, hh, mm in plan:
            when = ist(FRAUD_DAY, hh, mm)
            balance -= amount
            utr = make_utr(rng)
            self.c.transactions.append(Transaction(
                source_id="pending", row_ref=self._ref(),
                account=self.victim_account.number, ifsc=self.victim_account.ifsc,
                posted_at=when, amount=amount, direction="debit",
                balance_after=round(balance, 2), counterparty_account=acct.number,
                counterparty_name=acct.holder, channel="IMPS", utr=utr,
                narration=f"IMPS/{utr}/{acct.holder[:18]}",
            ))
            self.c.transactions.append(Transaction(
                source_id="pending", row_ref=self._ref(),
                account=acct.number, ifsc=acct.ifsc, posted_at=when,
                amount=amount, direction="credit",
                counterparty_account=self.victim_account.number,
                counterparty_name=self.victim_account.holder, channel="IMPS", utr=utr,
                narration=f"IMPS/{utr}/DESHMUKH PRECISION",
            ))
            self._dormancy_prelude(acct)

    def _dormancy_prelude(self, acct: Account) -> None:
        """A dormant account is not an empty one — it has an old, small history.

        FIN-01 depends on there being a *history* to be 10x larger than.
        """
        if getattr(acct, "_seeded", False):
            return
        object.__setattr__(acct, "_seeded", True)
        rng = self.rng
        bal = rng.uniform(1_000, 9_000)
        start = acct.dormant_since or (FRAUD_DAY - timedelta(days=365))
        for month_back in range(14, 11, -1):
            when = start - timedelta(days=30 * (month_back - 11))
            amt = round(rng.uniform(2_000, 18_000), 2)
            bal += amt
            self.c.transactions.append(Transaction(
                source_id="pending", row_ref=self._ref(), account=acct.number,
                ifsc=acct.ifsc, posted_at=when, amount=amt, direction="credit",
                balance_after=round(bal, 2), channel="NEFT", narration="TRANSFER",
                utr=make_utr(rng),
            ))

    def _layer_two_dispersal(self) -> None:
        """FIN-02 and FIN-03: 94% out to six payees within nine minutes."""
        rng = self.rng
        for i, parent in enumerate(self.layer1):
            received = sum(
                t.amount for t in self.c.transactions
                if t.account == parent.number and t.direction == "credit"
                and t.posted_at.date() == FRAUD_DAY.date()
            )
            if received <= 0:
                continue
            payees = self.layer2[i * 6:(i + 1) * 6]
            to_move = received * 0.94
            shares = [rng.uniform(0.8, 1.2) for _ in payees]
            total_share = sum(shares)
            base = ist(FRAUD_DAY, 10, 16 + i * 4)
            for payee, share in zip(payees, shares, strict=True):
                amt = round(to_move * share / total_share, 2)
                when = base + timedelta(minutes=rng.randint(0, 8), seconds=rng.randint(0, 59))
                utr = make_utr(rng)
                self.c.transactions.append(Transaction(
                    source_id="pending", row_ref=self._ref(), account=parent.number,
                    ifsc=parent.ifsc, posted_at=when, amount=amt, direction="debit",
                    counterparty_account=payee.number, counterparty_name=payee.holder,
                    channel="IMPS", utr=utr, narration=f"IMPS/{utr}/{payee.holder[:18]}",
                ))
                self.c.transactions.append(Transaction(
                    source_id="pending", row_ref=self._ref(), account=payee.number,
                    ifsc=payee.ifsc, posted_at=when, amount=amt, direction="credit",
                    counterparty_account=parent.number, counterparty_name=parent.holder,
                    channel="IMPS", utr=utr, narration=f"IMPS/{utr}/{parent.holder[:18]}",
                ))

        # Layer 2 converges on the two aggregators.
        for j, payee in enumerate(self.layer2):
            got = sum(t.amount for t in self.c.transactions
                      if t.account == payee.number and t.direction == "credit")
            if got <= 0:
                continue
            agg = self.aggregators[j % 2]
            amt = round(got * 0.91, 2)
            when = ist(FRAUD_DAY, 11, 5) + timedelta(minutes=rng.randint(0, 40))
            utr = make_utr(rng)
            self.c.transactions.append(Transaction(
                source_id="pending", row_ref=self._ref(), account=payee.number,
                ifsc=payee.ifsc, posted_at=when, amount=amt, direction="debit",
                counterparty_account=agg.number, counterparty_name=agg.holder,
                channel="IMPS", utr=utr, narration=f"IMPS/{utr}/{agg.holder[:18]}",
            ))
            self.c.transactions.append(Transaction(
                source_id="pending", row_ref=self._ref(), account=agg.number,
                ifsc=agg.ifsc, posted_at=when, amount=amt, direction="credit",
                counterparty_account=payee.number, counterparty_name=payee.holder,
                channel="IMPS", utr=utr, narration=f"IMPS/{utr}/{payee.holder[:18]}",
            ))

    def _cash_out(self) -> None:
        """FIN-05: withdrawals concentrated on three Ludhiana ATMs, fast."""
        rng = self.rng
        atms = [("ATMLDH0091", CELL_SITES["LDH_CIVIL_LINES"]),
                ("ATMLDH0104", CELL_SITES["LDH_GILL_RD"]),
                ("ATMLDH0233", CELL_SITES["LDH_FOCAL_POINT"])]
        for agg in self.aggregators:
            pooled = sum(t.amount for t in self.c.transactions
                         if t.account == agg.number and t.direction == "credit")
            remaining = pooled * 0.55
            when = ist(FRAUD_DAY, 11, 42)
            while remaining > 20_000:
                amt = float(min(remaining, rng.choice([20_000, 25_000, 30_000])))
                terminal, site = rng.choice(atms)
                self.c.transactions.append(Transaction(
                    source_id="pending", row_ref=self._ref(), account=agg.number,
                    ifsc=agg.ifsc, posted_at=when, amount=amt, direction="debit",
                    channel="ATM", terminal_id=terminal, narration=f"ATW/{terminal}/LUDHIANA",
                    latitude=site.latitude, longitude=site.longitude,
                ))
                remaining -= amt
                when += timedelta(minutes=rng.randint(2, 9))
            # FIN-10: the residue leaves through a payment aggregator merchant.
            self.c.transactions.append(Transaction(
                source_id="pending", row_ref=self._ref(), account=agg.number,
                ifsc=agg.ifsc, posted_at=when + timedelta(minutes=12),
                amount=round(pooled * 0.4, 2), direction="debit", channel="UPI",
                counterparty_name="QUICKPAY MERCHANT SERVICES",
                narration="UPI/MERCHANT/QUICKPAY-AGG-4471",
            ))

    def _commission_backflow(self) -> None:
        """FIN-09: 3% flowing back to layer-1 holders — proof they knew."""
        rng = self.rng
        for acct in self.layer1:
            passed = sum(t.amount for t in self.c.transactions
                         if t.account == acct.number and t.direction == "credit"
                         and t.posted_at.date() == FRAUD_DAY.date())
            if passed <= 0:
                continue
            agg = self.aggregators[0]
            for k in range(1, 3):
                when = ist(FRAUD_DAY + timedelta(days=k * 7), 19, rng.randint(0, 59))
                amt = round(passed * 0.03, 2)
                utr = make_utr(rng)
                self.c.transactions.append(Transaction(
                    source_id="pending", row_ref=self._ref(), account=agg.number,
                    ifsc=agg.ifsc, posted_at=when, amount=amt, direction="debit",
                    counterparty_account=acct.number, counterparty_name=acct.holder,
                    channel="UPI", utr=utr, narration=f"UPI/{utr}/COMM",
                ))
                self.c.transactions.append(Transaction(
                    source_id="pending", row_ref=self._ref(), account=acct.number,
                    ifsc=acct.ifsc, posted_at=when, amount=amt, direction="credit",
                    counterparty_account=agg.number, counterparty_name=agg.holder,
                    channel="UPI", utr=utr, narration=f"UPI/{utr}/COMM",
                ))

    def _broker_coordination(self) -> None:
        """The broker's actual tradecraft: talks to every mule, never the victim.

        This is what makes the broker structurally central. They are the only
        node connecting the mule-holder cluster to the handler, so betweenness
        centrality finds them even though they appear in no complaint, hold no
        flagged account, and never contact a victim. Volume- or amount-based
        ranking cannot surface this person; only network position can.
        """
        rng = self.rng
        ldh = sites_in("Ludhiana")
        mule_numbers = [a.registered_msisdn for a in self.layer1
                        if a.registered_msisdn]
        for day_offset in range(-28, 1, 2):
            day = FRAUD_DAY + timedelta(days=day_offset)
            for number in mule_numbers:
                if rng.random() < 0.4:
                    continue
                site = rng.choice(ldh)
                self.c.calls.append(CallRecord(
                    source_id="pending", row_ref=self._ref(),
                    caller=self.broker.msisdn, callee=number,
                    start=ist(day, rng.randint(9, 20), rng.randint(0, 59)),
                    duration_s=rng.randint(40, 400), direction="out",
                    cgi=site.cgi, latitude=site.latitude, longitude=site.longitude,
                ))
                if rng.random() < 0.5:
                    self.c.calls.append(CallRecord(
                        source_id="pending", row_ref=self._ref(),
                        caller=number, callee=self.broker.msisdn,
                        start=ist(day, rng.randint(9, 20), rng.randint(0, 59)),
                        duration_s=rng.randint(30, 300), direction="in",
                        cgi=site.cgi, latitude=site.latitude, longitude=site.longitude,
                    ))
            # Upward link to the handler — the broker is the only bridge.
            if rng.random() < 0.6:
                site = rng.choice(ldh)
                self.c.calls.append(CallRecord(
                    source_id="pending", row_ref=self._ref(),
                    caller=self.broker.msisdn, callee=self.handler.msisdn,
                    start=ist(day, rng.randint(20, 22), rng.randint(0, 59)),
                    duration_s=rng.randint(60, 600), direction="out",
                    cgi=site.cgi, latitude=site.latitude, longitude=site.longitude,
                ))

    def _broker_co_travel(self) -> None:
        """TEL-06: broker and a mule holder on the same towers, nine days.

        Neither ever calls the other — that is the tradecraft the rule defeats.
        """
        rng = self.rng
        route = [CELL_SITES["LDH_FOCAL_POINT"], CELL_SITES["LDH_GILL_RD"],
                 CELL_SITES["LDH_CIVIL_LINES"]]
        mule_msisdn = self.layer1[0].registered_msisdn or make_msisdn(rng)

        # Each person calls the SAME small set of contacts, as real people do.
        # Generating a fresh callee per call would hand the broker dozens of
        # one-off edges, inflating their degree and destroying the very signal
        # this pattern exists to create: high influence over few relationships.
        contacts = {
            self.broker.msisdn: [make_msisdn(rng) for _ in range(2)],
            mule_msisdn: [make_msisdn(rng) for _ in range(2)],
        }
        for day_offset in range(-30, 0, 3):
            day = FRAUD_DAY + timedelta(days=day_offset)
            for hop, site in enumerate(route):
                base_h = 11 + hop * 2
                for who in (self.broker.msisdn, mule_msisdn):
                    self.c.calls.append(CallRecord(
                        source_id="pending", row_ref=self._ref(),
                        caller=who, callee=rng.choice(contacts[who]),
                        start=ist(day, base_h, rng.randint(0, 25)),
                        duration_s=rng.randint(30, 240), direction="out",
                        cgi=site.cgi, latitude=site.latitude, longitude=site.longitude,
                    ))

    def _social_activity(self) -> None:
        """SOC-01 broadcast coupling and SOC-04 recruitment."""
        rng = self.rng
        channel = "@synth_settlement_desk"
        vpa = make_vpa("clearing.desk")

        # Broadcast minutes after each transaction cluster, three times over.
        for offset_days, hh, mm in [(0, 10, 11), (-6, 15, 22), (-11, 12, 39)]:
            day = FRAUD_DAY + timedelta(days=offset_days)
            self.c.social.append(SocialEvent(
                source_id="pending", row_ref=self._ref(),
                handle="@desk_operator_7", platform="telegram",
                occurred_at=ist(day, hh, mm), event_type="broadcast",
                channel=channel, text="batch cleared", linked_vpa=vpa,
                media_fingerprint="phash:8f31c0a95b2d",
            ))
            # Matching transaction cluster on the two non-fraud-day dates, so
            # the coupling is a repeated pattern rather than one coincidence.
            if offset_days != 0:
                agg = self.aggregators[0]
                for _ in range(rng.randint(3, 5)):
                    self.c.transactions.append(Transaction(
                        source_id="pending", row_ref=self._ref(), account=agg.number,
                        ifsc=agg.ifsc,
                        posted_at=ist(day, hh, mm - rng.randint(1, 9)),
                        amount=round(rng.uniform(40_000, 180_000), 2), direction="credit",
                        counterparty_account=make_account_number(rng),
                        channel="IMPS", utr=make_utr(rng), narration="IMPS/TRANSFER",
                    ))

        # SOC-04: recruitment posts naming the broker's number.
        for k in range(4):
            self.c.social.append(SocialEvent(
                source_id="pending", row_ref=self._ref(),
                handle=f"@acct_supply_{k}", platform="telegram",
                occurred_at=ist(FRAUD_DAY - timedelta(days=20 - k * 4), 20, 15),
                event_type="post", channel="@synth_kit_market",
                text="current account kit available, monthly payout, contact number in bio",
                linked_msisdn=self.broker.msisdn,
                media_fingerprint="phash:2b7740ee19c1",
            ))

        # SOC-02: handle churn — same fingerprint, new handle, old one deleted.
        for k, handle in enumerate(["@desk_operator_5", "@desk_operator_6"]):
            self.c.social.append(SocialEvent(
                source_id="pending", row_ref=self._ref(),
                handle=handle, platform="telegram",
                occurred_at=ist(FRAUD_DAY - timedelta(days=30 - k * 12), 18, 5),
                event_type="profile_update", channel=channel,
                text="settlement desk", linked_vpa=vpa,
                media_fingerprint="phash:8f31c0a95b2d",
            ))

    def _cross_state_reuse(self) -> None:
        """FIN-08: two layer-2 accounts already appear in prior cases.

        Emitted as prior-case transactions so the match is discovered by the
        engine, not asserted by a flag on the account.
        """
        rng = self.rng
        self.prior_case_accounts = [self.layer2[1], self.layer2[8]]
        for acct, state, days in [(self.layer2[1], "Telangana", 74),
                                  (self.layer2[8], "Rajasthan", 121)]:
            when = ist(FRAUD_DAY - timedelta(days=days), 14, rng.randint(0, 59))
            self.c.transactions.append(Transaction(
                source_id="pending", row_ref=self._ref(), account=acct.number,
                ifsc=acct.ifsc, posted_at=when,
                amount=round(rng.uniform(150_000, 600_000), 2), direction="credit",
                counterparty_account=make_account_number(rng),
                counterparty_name=f"PRIOR COMPLAINANT {state.upper()}",
                channel="IMPS", utr=make_utr(rng),
                narration=f"IMPS/PRIOR-CASE-{state.upper()}",
            ))


def build_corpus(seed: int = SEED) -> Corpus:
    return NarrativeBuilder(seed).build()
