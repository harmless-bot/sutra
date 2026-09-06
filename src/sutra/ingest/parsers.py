"""Format detection and parsing for heterogeneous evidence files.

The design goal is resilience to *schema drift* — the well-documented failure
mode where an operator silently reorders or renames a column and a positional
parser starts producing confidently wrong output. Two defences:

1. **Nothing is positional.** Columns are located by matching header text
   against a set of known aliases, so reordering is a non-event.
2. **Format is detected, not declared.** Each parser advertises a fingerprint
   (required header tokens); detection scores every candidate and picks the
   best. An officer never has to say what kind of file they are uploading, and
   a mislabelled file still parses correctly.

Adding support for a new bank or operator means adding one Parser subclass.
No detection logic, no rule, and no schema changes.
"""

from __future__ import annotations

import csv
import io
import json
from abc import ABC, abstractmethod
from collections.abc import Iterator
from pathlib import Path
from typing import ClassVar

import chardet

from sutra.ingest import normalise as N
from sutra.schema import (
    AccountProfile,
    CallRecord,
    DataSession,
    SocialEvent,
    Transaction,
)

Record = CallRecord | DataSession | Transaction | SocialEvent | AccountProfile

# Header aliases. Real operators and banks use all of these for the same field.
ALIASES: dict[str, set[str]] = {
    "caller":       {"calling_no", "a_party", "caller", "calling party", "msisdn_a", "from"},
    "callee":       {"called_no", "b_party", "callee", "called party", "msisdn_b", "to"},
    "call_date":    {"call_date", "date", "txn date", "call dt"},
    "call_time":    {"call_time", "time"},
    "timestamp":    {"event_timestamp", "datetime", "call_datetime", "timestamp", "date_time"},
    "duration":     {"dur(s)", "duration", "dur", "duration_s", "call_duration", "dur_sec"},
    "call_type":    {"call_type", "type", "direction", "event_type"},
    "imei":         {"imei", "device_imei", "equipment_id"},
    "imsi":         {"imsi", "sim_imsi", "subscriber_id"},
    "cgi":          {"first_cgi", "cgi", "cell_global_id", "cell_id", "last_cgi"},
    "latitude":     {"lat", "latitude"},
    "longitude":    {"long", "lon", "longitude"},
}


def _norm_header(value: str) -> str:
    return str(value or "").strip().lower().replace('"', "")


def _read_text(path: Path) -> str:
    """Read a file whatever its encoding — banks still ship latin-1."""
    raw = path.read_bytes()
    for encoding in ("utf-8", "utf-8-sig"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    guess = chardet.detect(raw[:200_000]).get("encoding") or "latin-1"
    return raw.decode(guess, errors="replace")


def _find_header(rows: list[list[str]], required: set[str], limit: int = 15) -> int | None:
    """Locate the real header row, skipping bank preamble and '#' banners.

    Statements routinely carry several lines of branding and disclaimers before
    the actual column headings, so row 0 is rarely the header.
    """
    for idx, row in enumerate(rows[:limit]):
        cells = {_norm_header(c) for c in row}
        if required <= cells:
            return idx
    return None


class Parser(ABC):
    """Base parser. Subclasses declare a fingerprint and yield canonical records."""

    name: ClassVar[str]
    kind: ClassVar[str]
    #: header tokens that must all be present for this parser to claim the file
    fingerprint: ClassVar[set[str]] = set()
    #: file suffixes this parser will consider
    suffixes: ClassVar[set[str]] = {".csv"}

    @classmethod
    def score(cls, path: Path) -> float:
        """Return 0..1 confidence that this parser handles `path`."""
        if path.suffix.lower() not in cls.suffixes:
            return 0.0
        try:
            text = _read_text(path)
        except OSError:
            return 0.0
        rows = list(csv.reader(io.StringIO(text)))
        if _find_header(rows, cls.fingerprint) is None:
            return 0.0
        return len(cls.fingerprint) / 10.0 + 0.5

    @abstractmethod
    def parse(self, path: Path, source_id: str) -> Iterator[Record]: ...

    # -- helpers for subclasses -----------------------------------------

    @staticmethod
    def _rows(path: Path, fingerprint: set[str]) -> tuple[list[str], list[list[str]]]:
        rows = list(csv.reader(io.StringIO(_read_text(path))))
        idx = _find_header(rows, fingerprint)
        if idx is None:
            return [], []
        return [_norm_header(c) for c in rows[idx]], rows[idx + 1:]

    @staticmethod
    def _col(header: list[str], field: str) -> int | None:
        """Locate a logical field in the header by alias, position-independently."""
        wanted = ALIASES.get(field, {field})
        for i, cell in enumerate(header):
            if cell in wanted:
                return i
        return None

    @staticmethod
    def _get(row: list[str], idx: int | None) -> str | None:
        if idx is None or idx >= len(row):
            return None
        return row[idx].strip() or None


# --- telecom ---------------------------------------------------------------


class CdrSplitDateTimeParser(Parser):
    """Operator A: separate CALL_DATE and CALL_TIME columns, MOC/MTC types."""

    name = "cdr.split_datetime"
    kind = "cdr"
    fingerprint = {"calling_no", "called_no", "call_date"}

    def parse(self, path: Path, source_id: str) -> Iterator[Record]:
        header, rows = self._rows(path, self.fingerprint)
        cols = {f: self._col(header, f) for f in
                ("caller", "callee", "call_date", "call_time", "duration",
                 "call_type", "imei", "imsi", "cgi", "latitude", "longitude")}
        for n, row in enumerate(rows, start=1):
            if not any(c.strip() for c in row):
                continue
            date_s = self._get(row, cols["call_date"])
            time_s = self._get(row, cols["call_time"]) or "00:00:00"
            start = N.to_utc(f"{date_s} {time_s}") if date_s else None
            caller = N.msisdn(self._get(row, cols["caller"]))
            callee = N.msisdn(self._get(row, cols["callee"]))
            if not (start and caller and callee):
                continue
            raw_type = (self._get(row, cols["call_type"]) or "").upper()
            lat = self._get(row, cols["latitude"])
            lon = self._get(row, cols["longitude"])
            yield CallRecord(
                source_id=source_id, row_ref=n, caller=caller, callee=callee,
                start=start,
                duration_s=N.duration_seconds(self._get(row, cols["duration"])),
                direction="in" if raw_type.startswith("MT") else "out",
                imei=N.imei(self._get(row, cols["imei"])),
                imsi=self._get(row, cols["imsi"]),
                cgi=self._get(row, cols["cgi"]),
                latitude=float(lat) if lat else None,
                longitude=float(lon) if lon else None,
            )


class CdrIsoTimestampParser(Parser):
    """Operator B: one ISO-8601 timestamp with offset; b_party precedes a_party."""

    name = "cdr.iso_timestamp"
    kind = "cdr"
    fingerprint = {"event_timestamp", "a_party", "b_party"}

    def parse(self, path: Path, source_id: str) -> Iterator[Record]:
        header, rows = self._rows(path, self.fingerprint)
        cols = {f: self._col(header, f) for f in
                ("timestamp", "caller", "callee", "duration", "call_type",
                 "imei", "imsi", "cgi")}
        for n, row in enumerate(rows, start=1):
            if not any(c.strip() for c in row):
                continue
            start = N.to_utc(self._get(row, cols["timestamp"]))
            caller = N.msisdn(self._get(row, cols["caller"]))
            callee = N.msisdn(self._get(row, cols["callee"]))
            if not (start and caller and callee):
                continue
            raw_type = (self._get(row, cols["call_type"]) or "").upper()
            yield CallRecord(
                source_id=source_id, row_ref=n, caller=caller, callee=callee,
                start=start,
                duration_s=N.duration_seconds(self._get(row, cols["duration"])),
                direction="in" if raw_type.endswith("IN") else "out",
                imei=N.imei(self._get(row, cols["imei"])),
                imsi=self._get(row, cols["imsi"]),
                cgi=self._get(row, cols["cgi"]),
            )


class IpdrParser(Parser):
    """IPDR NAT session log with epoch timestamps."""

    name = "ipdr.epoch"
    kind = "ipdr"
    fingerprint = {"msisdn", "session_start_epoch", "nat_public_ip"}

    #: destination endpoints resolved to an application class. In production
    #: this comes from a maintained reference list; the classification is a
    #: best-effort hint and is never presented as a confirmed fact.
    APP_HINTS: ClassVar[dict[str, str]] = {
        "198.51.100.77": "messaging-video",
        "198.51.100.21": "net-banking",
    }

    def parse(self, path: Path, source_id: str) -> Iterator[Record]:
        header, rows = self._rows(path, self.fingerprint)
        idx = {name: (header.index(name) if name in header else None) for name in
               ("msisdn", "session_start_epoch", "session_end_epoch", "private_ip",
                "nat_public_ip", "dest_ip", "dest_port", "ul_bytes", "dl_bytes",
                "imei", "cgi")}
        for n, row in enumerate(rows, start=1):
            if not any(c.strip() for c in row):
                continue
            start = N.to_utc(self._get(row, idx["session_start_epoch"]))
            end = N.to_utc(self._get(row, idx["session_end_epoch"]))
            number = N.msisdn(self._get(row, idx["msisdn"]))
            if not (start and end and number):
                continue
            dest = self._get(row, idx["dest_ip"]) or ""
            yield DataSession(
                source_id=source_id, row_ref=n, msisdn=number, start=start, end=end,
                private_ip=self._get(row, idx["private_ip"]) or "",
                nat_ip=self._get(row, idx["nat_public_ip"]) or "",
                dest_ip=dest,
                dest_port=int(self._get(row, idx["dest_port"]) or 0),
                bytes_up=int(self._get(row, idx["ul_bytes"]) or 0),
                bytes_down=int(self._get(row, idx["dl_bytes"]) or 0),
                imei=N.imei(self._get(row, idx["imei"])),
                cgi=self._get(row, idx["cgi"]),
                app_hint=self.APP_HINTS.get(dest),
            )


# --- financial -------------------------------------------------------------


def _channel_from(narration: str) -> str:
    text = (narration or "").upper()
    for token, channel in (("IMPS", "IMPS"), ("NEFT", "NEFT"), ("RTGS", "RTGS"),
                           ("UPI", "UPI"), ("ATW", "ATM"), ("ATM", "ATM"),
                           ("POS", "POS"), ("CASH", "CASH")):
        if token in text:
            return channel
    return "OTHER"


class StatementDrCrParser(Parser):
    """Bank A: preamble lines, Indian digit grouping, single Amount + Dr/Cr."""

    name = "statement.dr_cr"
    kind = "statement"
    fingerprint = {"txn date", "amount", "dr/cr"}

    def __init__(self, account_hint: str | None = None) -> None:
        self.account_hint = account_hint

    def _account_from_preamble(self, path: Path) -> str | None:
        for line in _read_text(path).splitlines()[:10]:
            if "account number" in line.lower():
                digits = "".join(ch for ch in line if ch.isdigit())
                if len(digits) >= 8:
                    return digits
        return None

    def parse(self, path: Path, source_id: str) -> Iterator[Record]:
        header, rows = self._rows(path, self.fingerprint)
        account = self.account_hint or self._account_from_preamble(path) or "UNKNOWN"
        idx = {n: (header.index(n) if n in header else None) for n in
               ("txn date", "txn time", "description", "amount", "dr/cr", "balance")}
        # Banks name the reference column half a dozen ways; take the first that
        # is present rather than assuming one spelling.
        ref_col = next((header.index(n) for n in
                        ("ref/cheque no", "ref", "ref no", "reference", "utr")
                        if n in header), None)
        # An explicit Account column wins over the preamble (bulk responses).
        acct_col = header.index("account") if "account" in header else None
        for n, row in enumerate(rows, start=1):
            if not any(c.strip() for c in row):
                continue
            # A separate time column is what makes minute-level cross-domain
            # correlation possible; without it every row collapses to midnight.
            date_s = self._get(row, idx["txn date"])
            time_s = self._get(row, idx["txn time"])
            when = N.to_utc(f"{date_s} {time_s}" if time_s else date_s)
            value = N.amount(self._get(row, idx["amount"]))
            if when is None or value is None:
                continue
            narration = N.clean(self._get(row, idx["description"]))
            drcr = (self._get(row, idx["dr/cr"]) or "").upper()
            yield Transaction(
                source_id=source_id, row_ref=n,
                account=self._get(row, acct_col) or account,
                posted_at=when, amount=abs(value),
                direction="credit" if drcr.startswith("C") else "debit",
                balance_after=N.amount(self._get(row, idx["balance"])),
                channel=_channel_from(narration),  # type: ignore[arg-type]
                utr=self._get(row, ref_col),
                narration=narration,
            )


class StatementSplitAmountParser(Parser):
    """Bank B: separate Withdrawal/Deposit columns, no running balance."""

    name = "statement.split_amount"
    kind = "statement"
    fingerprint = {"date", "particulars", "withdrawal amt."}

    def _account_from_preamble(self, path: Path) -> str | None:
        first = _read_text(path).splitlines()[0] if _read_text(path) else ""
        digits = "".join(ch for ch in first if ch.isdigit())
        return digits if len(digits) >= 8 else None

    def parse(self, path: Path, source_id: str) -> Iterator[Record]:
        header, rows = self._rows(path, self.fingerprint)
        account = self._account_from_preamble(path) or "UNKNOWN"
        idx = {n: (header.index(n) if n in header else None) for n in
               ("date", "particulars", "withdrawal amt.", "deposit amt.", "ref no")}
        for n, row in enumerate(rows, start=1):
            if not any(c.strip() for c in row):
                continue
            when = N.to_utc(self._get(row, idx["date"]))
            withdrawal = N.amount(self._get(row, idx["withdrawal amt."]))
            deposit = N.amount(self._get(row, idx["deposit amt."]))
            if when is None or (withdrawal is None and deposit is None):
                continue
            narration = N.clean(self._get(row, idx["particulars"]))
            yield Transaction(
                source_id=source_id, row_ref=n, account=account, posted_at=when,
                amount=abs(deposit if deposit else withdrawal),  # type: ignore[arg-type]
                direction="credit" if deposit else "debit",
                channel=_channel_from(narration),  # type: ignore[arg-type]
                utr=self._get(row, idx["ref no"]), narration=narration,
            )


class StatementPdfParser(Parser):
    """Bank C: e-statement PDF with a text layer.

    Page furniture (repeated headers, the synthetic-data banner) is skipped by
    requiring a parseable leading date on every candidate line.
    """

    name = "statement.pdf"
    kind = "statement"
    suffixes = {".pdf"}

    @classmethod
    def score(cls, path: Path) -> float:
        return 0.9 if path.suffix.lower() == ".pdf" else 0.0

    def parse(self, path: Path, source_id: str) -> Iterator[Record]:
        import pdfplumber

        account = "UNKNOWN"
        row_no = 0
        with pdfplumber.open(path) as pdf:
            for page in pdf.pages:
                for line in (page.extract_text() or "").splitlines():
                    line = line.strip()
                    if "Statement of Account" in line:
                        digits = "".join(ch for ch in line if ch.isdigit())
                        if len(digits) >= 8:
                            account = digits
                        continue
                    parts = line.split()
                    if len(parts) < 4:
                        continue
                    # The layout is "<date> <HH:MM> <narration...>"; fold the
                    # time into the timestamp when it is present.
                    has_time = len(parts) > 1 and ":" in parts[1] and len(parts[1]) <= 5
                    when = N.to_utc(f"{parts[0]} {parts[1]}" if has_time else parts[0])
                    if when is None:
                        continue  # header, banner, or wrapped narration
                    drcr = next((p for p in parts if p.upper() in ("CR", "DR")), None)
                    if drcr is None:
                        continue
                    at = parts.index(drcr)
                    value = N.amount(parts[at - 1]) if at >= 1 else None
                    if value is None:
                        continue
                    row_no += 1
                    # Layout: date [time] narration... ref amount CR|DR balance.
                    # The reference sits immediately before the amount. Without
                    # capturing it, the victim's outgoing transfers can never be
                    # paired against the credits on the beneficiary statements,
                    # and the single most important link in the case — victim to
                    # first-layer mule — is silently missing from the graph.
                    ref = parts[at - 2] if at >= 2 else None
                    if ref is not None and not ref.isdigit():
                        ref = None
                    start = 2 if has_time else 1
                    narration = N.clean(" ".join(parts[start:max(start, at - 2)]))
                    yield Transaction(
                        source_id=source_id, row_ref=row_no, account=account,
                        posted_at=when, amount=abs(value),
                        direction="credit" if drcr.upper() == "CR" else "debit",
                        balance_after=N.amount(parts[at + 1]) if at + 1 < len(parts) else None,
                        channel=_channel_from(narration),  # type: ignore[arg-type]
                        utr=ref, narration=narration,
                    )


class KycMasterParser(Parser):
    """Bank customer-master response: the account-to-identity bridge.

    Deliberately kept separate from the statement parsers. A statement says
    what an account did; this says who it belongs to and which mobile is
    registered against it. Entity resolution across telecom and finance is
    impossible without it.
    """

    name = "kyc.customer_master"
    kind = "kyc"
    fingerprint = {"account no", "customer name", "registered mobile"}

    def parse(self, path: Path, source_id: str) -> Iterator[Record]:
        header, rows = self._rows(path, self.fingerprint)
        idx = {n: (header.index(n) if n in header else None) for n in
               ("account no", "customer name", "ifsc", "registered mobile",
                "email", "address", "account opened", "branch", "cust id")}
        for n, row in enumerate(rows, start=1):
            account = self._get(row, idx["account no"])
            name = self._get(row, idx["customer name"])
            if not account or not name:
                continue
            yield AccountProfile(
                source_id=source_id, row_ref=n, account=account,
                holder_name=N.clean(name), ifsc=self._get(row, idx["ifsc"]),
                bank="SYNBANK",
                registered_msisdn=N.msisdn(self._get(row, idx["registered mobile"])),
                email=self._get(row, idx["email"]),
                address=N.clean(self._get(row, idx["address"])),
                opened_on=N.to_utc(self._get(row, idx["account opened"])),
                branch=self._get(row, idx["branch"]),
                customer_id=self._get(row, idx["cust id"]),
            )


# --- social ----------------------------------------------------------------


class SocialJsonParser(Parser):
    """Platform lawful-disclosure response: JSON, millisecond epochs."""

    name = "social.json"
    kind = "social"
    suffixes = {".json"}

    @classmethod
    def score(cls, path: Path) -> float:
        if path.suffix.lower() != ".json":
            return 0.0
        try:
            payload = json.loads(_read_text(path))
        except json.JSONDecodeError:
            return 0.0
        return 0.95 if isinstance(payload, dict) and "records" in payload else 0.3

    def parse(self, path: Path, source_id: str) -> Iterator[Record]:
        payload = json.loads(_read_text(path))
        for n, rec in enumerate(payload.get("records", []), start=1):
            when = N.to_utc(rec.get("ts_ms"))
            if when is None or not rec.get("handle"):
                continue
            content = rec.get("content") or {}
            ident = rec.get("identifiers") or {}
            yield SocialEvent(
                source_id=source_id, row_ref=n, handle=rec["handle"],
                platform=rec.get("platform", "unknown"), occurred_at=when,
                event_type=rec.get("type", "post"),
                channel=rec.get("channel"), text=N.clean(content.get("text")),
                linked_vpa=ident.get("vpa"),
                linked_msisdn=N.msisdn(ident.get("msisdn")),
                media_fingerprint=content.get("media_hash"),
            )


# --- dispatch --------------------------------------------------------------

PARSERS: list[type[Parser]] = [
    CdrSplitDateTimeParser, CdrIsoTimestampParser, IpdrParser,
    StatementDrCrParser, StatementSplitAmountParser, StatementPdfParser,
    KycMasterParser, SocialJsonParser,
]


def detect(path: Path) -> tuple[type[Parser] | None, float]:
    """Pick the parser most confident about this file."""
    scored = sorted(((p, p.score(path)) for p in PARSERS), key=lambda x: x[1], reverse=True)
    best, confidence = scored[0]
    return (best, confidence) if confidence > 0 else (None, 0.0)


def parse_file(path: Path, source_id: str) -> tuple[list[Record], str | None]:
    """Detect the format and parse. Returns (records, parser name)."""
    parser_cls, _confidence = detect(Path(path))
    if parser_cls is None:
        return [], None
    return list(parser_cls().parse(Path(path), source_id)), parser_cls.name
