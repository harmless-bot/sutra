"""Indexed view of a case's records, shared by every rule.

Rules are written against this rather than raw lists. Without it, 26 rules each
scanning 22,000 records turns into half a million passes; with it, every lookup
a rule needs is a dict access. It also means a rule reads as domain logic rather
than as iteration boilerplate.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from functools import cached_property

from sutra.schema import (
    AccountProfile,
    CallRecord,
    DataSession,
    SocialEvent,
    SourceFile,
    Transaction,
)


@dataclass
class RuleContext:
    """Everything a rule may look at, pre-indexed."""

    calls: list[CallRecord] = field(default_factory=list)
    sessions: list[DataSession] = field(default_factory=list)
    transactions: list[Transaction] = field(default_factory=list)
    social: list[SocialEvent] = field(default_factory=list)
    profiles: list[AccountProfile] = field(default_factory=list)
    sources: dict[str, SourceFile] = field(default_factory=dict)

    #: identifiers seen in other case files or the Suspect Registry, used by
    #: FIN-08. Supplied by the case loader, never inferred here.
    prior_case_identifiers: set[str] = field(default_factory=set)

    #: accounts exempt from financial rules — salary disbursement, registered
    #: merchants, aggregators, corporate sweeps. AGENTS.md ranks this the single
    #: most important false-positive control.
    whitelisted_accounts: set[str] = field(default_factory=set)

    # -- telecom indexes -------------------------------------------------

    @cached_property
    def calls_by_number(self) -> dict[str, list[CallRecord]]:
        idx: dict[str, list[CallRecord]] = defaultdict(list)
        for c in self.calls:
            idx[c.caller].append(c)
            if c.callee != c.caller:
                idx[c.callee].append(c)
        return idx

    @cached_property
    def outbound_by_number(self) -> dict[str, list[CallRecord]]:
        idx: dict[str, list[CallRecord]] = defaultdict(list)
        for c in self.calls:
            idx[c.caller].append(c)
        return idx

    @cached_property
    def inbound_by_number(self) -> dict[str, list[CallRecord]]:
        idx: dict[str, list[CallRecord]] = defaultdict(list)
        for c in self.calls:
            idx[c.callee].append(c)
        return idx

    @cached_property
    def imsis_by_imei(self) -> dict[str, set[str]]:
        idx: dict[str, set[str]] = defaultdict(set)
        for c in self.calls:
            if c.imei and c.imsi:
                idx[c.imei].add(c.imsi)
        return idx

    @cached_property
    def numbers_by_imei(self) -> dict[str, set[str]]:
        idx: dict[str, set[str]] = defaultdict(set)
        for c in self.calls:
            if c.imei:
                idx[c.imei].add(c.caller)
        return idx

    @cached_property
    def sessions_by_number(self) -> dict[str, list[DataSession]]:
        idx: dict[str, list[DataSession]] = defaultdict(list)
        for s in self.sessions:
            idx[s.msisdn].append(s)
        return idx

    @cached_property
    def cell_visits(self) -> dict[str, list[tuple[datetime, str]]]:
        """number -> chronological (time, cgi) pings, for co-travel and velocity."""
        idx: dict[str, list[tuple[datetime, str]]] = defaultdict(list)
        for c in self.calls:
            if c.cgi:
                idx[c.caller].append((c.start, c.cgi))
        for s in self.sessions:
            if s.cgi:
                idx[s.msisdn].append((s.start, s.cgi))
        for number in idx:
            idx[number].sort(key=lambda p: p[0])
        return idx

    # -- financial indexes -----------------------------------------------

    @cached_property
    def txns_by_account(self) -> dict[str, list[Transaction]]:
        idx: dict[str, list[Transaction]] = defaultdict(list)
        for t in self.transactions:
            idx[t.account].append(t)
        for acct in idx:
            idx[acct].sort(key=lambda t: t.posted_at)
        return idx

    @cached_property
    def accounts(self) -> list[str]:
        return sorted(self.txns_by_account)

    def credits(self, account: str) -> list[Transaction]:
        return [t for t in self.txns_by_account.get(account, []) if t.direction == "credit"]

    def debits(self, account: str) -> list[Transaction]:
        return [t for t in self.txns_by_account.get(account, []) if t.direction == "debit"]

    @cached_property
    def profile_by_account(self) -> dict[str, AccountProfile]:
        return {p.account: p for p in self.profiles}

    # -- social indexes ---------------------------------------------------

    @cached_property
    def social_by_handle(self) -> dict[str, list[SocialEvent]]:
        idx: dict[str, list[SocialEvent]] = defaultdict(list)
        for e in self.social:
            idx[e.handle].append(e)
        return idx

    @cached_property
    def social_by_fingerprint(self) -> dict[str, list[SocialEvent]]:
        idx: dict[str, list[SocialEvent]] = defaultdict(list)
        for e in self.social:
            if e.media_fingerprint:
                idx[e.media_fingerprint].append(e)
        return idx

    # -- cross-domain helpers ---------------------------------------------

    def transactions_near(self, when: datetime, window: timedelta) -> list[Transaction]:
        """Transactions within +/- `window` of an instant — the SOC-01 primitive."""
        lo, hi = when - window, when + window
        return [t for t in self.transactions if lo <= t.posted_at <= hi]

    def is_whitelisted(self, account: str) -> bool:
        return account in self.whitelisted_accounts

    def summary(self) -> dict[str, int]:
        return {
            "calls": len(self.calls),
            "sessions": len(self.sessions),
            "transactions": len(self.transactions),
            "social_events": len(self.social),
            "accounts": len(self.accounts),
            "numbers": len(self.calls_by_number),
            "sources": len(self.sources),
        }
