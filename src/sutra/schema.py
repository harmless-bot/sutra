"""Canonical record schema.

Every ingested file — whatever operator or bank it came from, whatever column
order or date format it used — is normalised into these records. Rules read
only these types, never raw source rows. That separation is what lets a new
operator format be supported by writing one parser rather than touching
detection logic.

Two invariants hold across every record type:

1. `source_id` always points back to the ingested file (and therefore to its
   SHA-256, captured on receipt). No record exists without provenance.
2. All timestamps are timezone-aware UTC. Operator and bank exports arrive in
   IST, in a dozen formats, sometimes without an offset at all; normalising at
   the boundary is what makes cross-domain minute-level correlation possible.
"""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class Domain(StrEnum):
    TELECOM = "telecom"
    FINANCIAL = "financial"
    SOCIAL = "social"


class Confidence(StrEnum):
    """Link confidence tier. See AGENTS.md — this drives what may reach court."""

    CONFIRMED = "confirmed"       # exact match on a unique identifier
    CORROBORATED = "corroborated"  # inference backed by >=2 independent domains
    INFERRED = "inferred"         # probabilistic; investigative lead ONLY


class _Record(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    source_id: str = Field(description="Ingested file this row came from")
    row_ref: int = Field(description="1-indexed row within the source file")


# --- telecom ---------------------------------------------------------------


class CallRecord(_Record):
    """One CDR row: a voice call or SMS."""

    domain: Literal[Domain.TELECOM] = Domain.TELECOM
    caller: str                      # E.164
    callee: str                      # E.164
    start: datetime                  # UTC
    duration_s: int
    direction: Literal["in", "out"]
    call_type: Literal["voice", "sms"] = "voice"
    imei: str | None = None
    imsi: str | None = None
    cgi: str | None = None           # serving cell at call start
    latitude: float | None = None
    longitude: float | None = None


class DataSession(_Record):
    """One IPDR row: a NAT-translated data session.

    This is how OTT calls become visible. A digital-arrest video call appears
    here as a long session to a messaging endpoint, and nowhere in the CDR.
    """

    domain: Literal[Domain.TELECOM] = Domain.TELECOM
    msisdn: str
    start: datetime
    end: datetime
    private_ip: str
    nat_ip: str
    dest_ip: str
    dest_port: int
    bytes_up: int
    bytes_down: int
    imei: str | None = None
    cgi: str | None = None
    app_hint: str | None = None      # resolved from dest_ip, best-effort

    @property
    def duration_s(self) -> int:
        return int((self.end - self.start).total_seconds())


# --- financial -------------------------------------------------------------


class Transaction(_Record):
    """One line of a bank statement."""

    domain: Literal[Domain.FINANCIAL] = Domain.FINANCIAL
    account: str
    ifsc: str | None = None
    posted_at: datetime
    amount: float                    # always positive
    direction: Literal["credit", "debit"]
    balance_after: float | None = None
    counterparty_account: str | None = None
    counterparty_name: str | None = None
    channel: Literal["IMPS", "NEFT", "RTGS", "UPI", "ATM", "POS", "CASH", "OTHER"] = "OTHER"
    utr: str | None = None
    narration: str = ""
    terminal_id: str | None = None   # ATM / POS, when channel is ATM or POS
    latitude: float | None = None
    longitude: float | None = None


# --- social / OSINT --------------------------------------------------------


class SocialEvent(_Record):
    """One observed social media artefact — a post, a broadcast, a join."""

    domain: Literal[Domain.SOCIAL] = Domain.SOCIAL
    handle: str
    platform: str
    occurred_at: datetime
    event_type: Literal["post", "broadcast", "join", "leave", "profile_update"]
    channel: str | None = None
    text: str = ""
    linked_vpa: str | None = None    # payment identifier published in content
    linked_msisdn: str | None = None  # only when platform-confirmed, not guessed
    media_fingerprint: str | None = None  # perceptual hash, for SOC-02 / SOC-06


# --- provenance ------------------------------------------------------------


class SourceFile(BaseModel):
    """An ingested evidence file, hashed on receipt before any parsing.

    `sha256` is computed on the bytes as received. It is the value that appears
    in the Section 63 BSA Part A schedule and the value a court will re-compute
    against the seized original.
    """

    model_config = ConfigDict(frozen=True)

    source_id: str
    filename: str
    sha256: str
    size_bytes: int
    received_at: datetime
    institution: str | None = None   # bank or operator that supplied it
    kind: Literal["cdr", "ipdr", "statement", "kyc", "social", "unknown"] = "unknown"
    parser: str | None = None
    rows_parsed: int = 0
    notes: str = ""


# --- reference data --------------------------------------------------------


class AccountProfile(_Record):
    """Bank KYC / account-master detail, supplied alongside a statement.

    This is reference data, not an event, and it is what makes entity
    resolution possible at all: a statement never states who owns the account
    or which mobile number is registered against it, so without the KYC
    response an account can never be joined to a telecom identity. Banks supply
    it routinely under a Section 94 BNSS notice.
    """

    domain: Literal[Domain.FINANCIAL] = Domain.FINANCIAL
    account: str
    holder_name: str
    ifsc: str | None = None
    bank: str | None = None
    registered_msisdn: str | None = None
    email: str | None = None
    address: str = ""
    opened_on: datetime | None = None
    branch: str | None = None
    customer_id: str | None = None
