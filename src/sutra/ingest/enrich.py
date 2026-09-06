"""Post-parse enrichment: recover facts a statement implies but does not state.

Real bank statements are far poorer than the canonical schema allows for. They
carry a date, a narration, a reference number and an amount — and frequently no
counterparty account number at all. Yet reconstructing who paid whom is the
entire point of financial analysis.

Investigators solve this by hand, matching the UTR (Unique Transaction
Reference) printed on the debit side of one statement against the same UTR on
the credit side of another. This module does that mechanically, plus a few
narration extractions that are otherwise lost.

Everything here is derived, not asserted: enrichment only ever fills fields that
were absent, never overwrites a value the bank actually supplied.
"""

from __future__ import annotations

import re
from collections import defaultdict

from sutra.schema import Transaction

# "ATW/ATMLDH0091/LUDHIANA" -> ATMLDH0091
_TERMINAL = re.compile(r"\b(?:ATW|ATM|POS)[/\-\s]+([A-Z0-9]{6,})", re.IGNORECASE)
# "IMPS/758883140518/RAJESH KUMAR" -> RAJESH KUMAR
_NARRATION_NAME = re.compile(
    r"^(?:IMPS|NEFT|RTGS|UPI)[/\-]\w+[/\-](.+)$", re.IGNORECASE)


def link_by_utr(transactions: list[Transaction]) -> list[Transaction]:
    """Pair debits with credits sharing a UTR and fill in the counterparties.

    A transfer between two accounts we hold statements for appears twice: once
    as a debit, once as a credit, both carrying the same reference. Matching on
    that reference recovers the edge that neither statement states outright.

    Where only one side is held (the counterparty banks elsewhere, or was never
    requested), the transaction is returned unchanged — a missing edge, which
    the interface must draw as missing rather than as absent activity.
    """
    by_utr: dict[str, list[Transaction]] = defaultdict(list)
    for t in transactions:
        if t.utr:
            by_utr[t.utr].append(t)

    resolved: dict[int, tuple[str | None, str | None]] = {}
    for group in by_utr.values():
        if len(group) != 2:
            continue  # 1 = counterparty not held; >2 = reference collision
        a, b = group
        if a.direction == b.direction or abs(a.amount - b.amount) > 0.01:
            continue  # not a matched pair
        resolved[id(a)] = (b.account, b.counterparty_name)
        resolved[id(b)] = (a.account, a.counterparty_name)

    out: list[Transaction] = []
    for t in transactions:
        account, _name = resolved.get(id(t), (None, None))
        updates: dict[str, object] = {}

        if account and not t.counterparty_account:
            updates["counterparty_account"] = account

        if not t.terminal_id and (m := _TERMINAL.search(t.narration or "")):
            updates["terminal_id"] = m.group(1).upper()

        if not t.counterparty_name and (m := _NARRATION_NAME.match(t.narration or "")):
            candidate = m.group(1).strip()
            if candidate and not candidate.isdigit():
                updates["counterparty_name"] = candidate

        out.append(t.model_copy(update=updates) if updates else t)
    return out


def prior_case_identifiers(transactions: list[Transaction]) -> set[str]:
    """Accounts touched by a record referencing another case file.

    In production this set comes from the Suspect Registry and the national case
    corpus. Here it is derived from the narration marker the bank supplied, so
    that FIN-08 discovers the reuse from the evidence rather than being told.
    """
    return {
        t.account for t in transactions
        if "PRIOR-CASE" in (t.narration or "").upper()
    }


def enrich(transactions: list[Transaction]) -> tuple[list[Transaction], set[str]]:
    """Run every enrichment pass. Returns (transactions, prior-case accounts)."""
    linked = link_by_utr(transactions)
    return linked, prior_case_identifiers(linked)
