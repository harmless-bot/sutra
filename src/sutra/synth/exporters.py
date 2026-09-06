"""Export the canonical corpus into deliberately heterogeneous source files.

The point of this module is *entropy*. A demo that ingests one clean CSV proves
nothing — every team can do that. Real operator and bank exports disagree about
column names, column order, date format, timezone handling, number formatting,
header junk, and encoding. The ingest pipeline earns its keep by absorbing that.

What each writer deliberately gets "wrong", mirroring real exports:

  Airtel-style CDR   dd/mm/yyyy + separate time column, IST implied, no offset
  Jio-style CDR      ISO-8601 with +05:30, different column names and order,
                     duration as mm:ss rather than seconds
  SYNBANK statement  Indian digit grouping (1,25,000.00), Dr/Cr suffix column,
                     dd-mon-yy dates, four lines of preamble before the header
  UCO-style CSV      separate withdrawal/deposit columns, no balance, latin-1
  IPDR               epoch seconds, IPv4 and IPv6 mixed
  Social export      JSON with millisecond epoch timestamps

Every file carries the synthetic-data banner in a comment or header row.
"""

from __future__ import annotations

import csv
import json
from collections import defaultdict
from datetime import UTC, datetime, timedelta
from pathlib import Path

from sutra.schema import CallRecord, DataSession, SocialEvent, Transaction
from sutra.synth.identifiers import CORPUS_BANNER
from sutra.synth.narrative import Corpus

IST = timedelta(hours=5, minutes=30)


def _local(dt: datetime) -> datetime:
    """Render a UTC instant back to IST wall-clock, as an operator would."""
    return dt.astimezone(UTC) + IST


def _inr(amount: float) -> str:
    """Indian digit grouping: 1234567.5 -> '12,34,567.50'."""
    neg = amount < 0
    whole, frac = divmod(round(abs(amount) * 100), 100)
    s = str(whole)
    if len(s) > 3:
        head, tail = s[:-3], s[-3:]
        parts = []
        while len(head) > 2:
            parts.insert(0, head[-2:])
            head = head[:-2]
        if head:
            parts.insert(0, head)
        s = ",".join(parts) + "," + tail
    return f"{'-' if neg else ''}{s}.{frac:02d}"


# --- telecom ---------------------------------------------------------------


def write_cdr_airtel_style(calls: list[CallRecord], path: Path, subscribers: set[str]) -> Path:
    """Operator A: dd/mm/yyyy, separate time column, duration in seconds."""
    rows = [c for c in calls if c.caller in subscribers or c.callee in subscribers]
    with path.open("w", newline="", encoding="utf-8") as fh:
        fh.write(f"# {CORPUS_BANNER}\n")
        fh.write("# Subscriber Call Data Record Extract | Format: LEA-CDR-v2\n")
        w = csv.writer(fh)
        w.writerow(["CALLING_NO", "CALLED_NO", "CALL_DATE", "CALL_TIME",
                    "DUR(S)", "CALL_TYPE", "IMEI", "IMSI", "FIRST_CGI", "LAT", "LONG"])
        for c in rows:
            lt = _local(c.start)
            w.writerow([
                c.caller.replace("+91", "0"),          # operators drop the country code
                c.callee.replace("+91", "0"),
                lt.strftime("%d/%m/%Y"), lt.strftime("%H:%M:%S"),
                c.duration_s, "MOC" if c.direction == "out" else "MTC",
                c.imei or "", c.imsi or "", c.cgi or "",
                f"{c.latitude:.6f}" if c.latitude else "",
                f"{c.longitude:.6f}" if c.longitude else "",
            ])
    return path


def write_cdr_jio_style(calls: list[CallRecord], path: Path, subscribers: set[str]) -> Path:
    """Operator B: ISO-8601 with offset, different names/order, mm:ss duration."""
    rows = [c for c in calls if c.caller in subscribers or c.callee in subscribers]
    with path.open("w", newline="", encoding="utf-8") as fh:
        fh.write(f"# {CORPUS_BANNER}\n")
        w = csv.writer(fh)
        w.writerow(["event_timestamp", "b_party", "a_party", "duration",
                    "type", "device_imei", "sim_imsi", "cell_global_id"])
        for c in rows:
            mins, secs = divmod(c.duration_s, 60)
            w.writerow([
                _local(c.start).strftime("%Y-%m-%dT%H:%M:%S+05:30"),
                c.callee, c.caller, f"{mins:02d}:{secs:02d}",
                "VOICE_OUT" if c.direction == "out" else "VOICE_IN",
                c.imei or "", c.imsi or "", c.cgi or "",
            ])
    return path


def write_ipdr(sessions: list[DataSession], path: Path) -> Path:
    """IPDR: epoch seconds, the format that breaks desktop spreadsheets."""
    with path.open("w", newline="", encoding="utf-8") as fh:
        fh.write(f"# {CORPUS_BANNER}\n")
        w = csv.writer(fh)
        w.writerow(["msisdn", "session_start_epoch", "session_end_epoch",
                    "private_ip", "nat_public_ip", "dest_ip", "dest_port",
                    "ul_bytes", "dl_bytes", "imei", "cgi"])
        for s in sessions:
            w.writerow([
                s.msisdn.replace("+91", ""), int(s.start.timestamp()),
                int(s.end.timestamp()), s.private_ip, s.nat_ip, s.dest_ip,
                s.dest_port, s.bytes_up, s.bytes_down, s.imei or "", s.cgi or "",
            ])
    return path


# --- financial -------------------------------------------------------------


def write_statement_synbank(txns: list[Transaction], account: str, path: Path) -> Path:
    """Bank A: preamble junk, Indian grouping, Dr/Cr column, dd-mon-yy."""
    rows = sorted([t for t in txns if t.account == account], key=lambda t: t.posted_at)
    with path.open("w", newline="", encoding="utf-8") as fh:
        fh.write(f"{CORPUS_BANNER}\n")
        fh.write("SYNBANK LIMITED - STATEMENT OF ACCOUNT\n")
        fh.write(f"Account Number: {account}\n")
        fh.write("This is a computer generated statement.\n")
        fh.write("\n")
        w = csv.writer(fh)
        w.writerow(["Txn Date", "Txn Time", "Value Date", "Description",
                    "Ref/Cheque No", "Amount", "Dr/Cr", "Balance"])
        for t in rows:
            lt = _local(t.posted_at)
            w.writerow([
                lt.strftime("%d-%b-%y"), lt.strftime("%H:%M:%S"),
                lt.strftime("%d-%b-%y"),
                t.narration or t.channel, t.utr or "",
                _inr(t.amount), "CR" if t.direction == "credit" else "DR",
                _inr(t.balance_after) if t.balance_after is not None else "",
            ])
    return path


def write_statement_split_columns(txns: list[Transaction], account: str, path: Path) -> Path:
    """Bank B: separate withdrawal/deposit columns, no balance, latin-1."""
    rows = sorted([t for t in txns if t.account == account], key=lambda t: t.posted_at)
    with path.open("w", newline="", encoding="latin-1", errors="replace") as fh:
        w = csv.writer(fh)
        w.writerow([f"SYNTHETIC TEST DATA - account {account}"])
        w.writerow(["Date", "Particulars", "Withdrawal Amt.", "Deposit Amt.", "Ref No"])
        for t in rows:
            lt = _local(t.posted_at)
            w.writerow([
                lt.strftime("%d/%m/%Y %H:%M:%S"),
                (t.narration or t.channel)[:60],
                f"{t.amount:.2f}" if t.direction == "debit" else "",
                f"{t.amount:.2f}" if t.direction == "credit" else "",
                t.utr or "",
            ])
    return path


def write_statement_pdf(txns: list[Transaction], account: str, path: Path,
                        holder: str = "") -> Path:
    """Bank C: a real PDF with a text layer, as a bank's e-statement arrives.

    Text-layer rather than scanned: OCR is a separate problem and is not on the
    hackathon critical path. The parser still has to cope with page furniture,
    repeated headers, and wrapped narration.
    """
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.units import mm
    from reportlab.pdfgen import canvas as pdfcanvas

    rows = sorted([t for t in txns if t.account == account], key=lambda t: t.posted_at)
    cv = pdfcanvas.Canvas(str(path), pagesize=A4)
    _width, height = A4
    y = height - 20 * mm

    def header() -> float:
        nonlocal y
        y = height - 18 * mm
        cv.setFont("Helvetica-Bold", 11)
        cv.drawString(18 * mm, y, "SYNBANK LIMITED")
        y -= 5 * mm
        cv.setFont("Helvetica", 7)
        cv.drawString(18 * mm, y, CORPUS_BANNER[:110])
        y -= 6 * mm
        cv.setFont("Helvetica", 9)
        cv.drawString(18 * mm, y, f"Statement of Account : {account}")
        y -= 4.5 * mm
        if holder:
            cv.drawString(18 * mm, y, f"Account Holder : {holder}")
            y -= 4.5 * mm
        y -= 2 * mm
        cv.setFont("Helvetica-Bold", 8)
        for label, x in [("Date", 18), ("Time", 38), ("Narration", 56),
                         ("Ref", 116), ("Amount", 146), ("Dr/Cr", 168),
                         ("Balance", 180)]:
            cv.drawString(x * mm, y, label)
        y -= 2 * mm
        cv.line(18 * mm, y, 195 * mm, y)
        y -= 4 * mm
        cv.setFont("Helvetica", 8)
        return y

    header()
    for t in rows:
        if y < 22 * mm:
            cv.showPage()
            header()
        lt = _local(t.posted_at)
        cv.drawString(18 * mm, y, lt.strftime("%d-%m-%Y"))
        cv.drawString(38 * mm, y, lt.strftime("%H:%M"))
        cv.drawString(56 * mm, y, (t.narration or t.channel)[:34])
        cv.drawString(116 * mm, y, (t.utr or "")[:12])
        cv.drawRightString(166 * mm, y, _inr(t.amount))
        cv.drawString(168 * mm, y, "CR" if t.direction == "credit" else "DR")
        cv.drawRightString(196 * mm, y,
                           _inr(t.balance_after) if t.balance_after is not None else "-")
        y -= 4.2 * mm
    cv.save()
    return path


def write_kyc_master(builder, path: Path) -> Path:
    """Bank KYC / account-master response.

    Supplied alongside statements under a Section 94 BNSS notice. This is the
    only file in the bundle that joins an account number to a human identity
    and a registered mobile — without it, entity resolution across the
    financial and telecom domains is impossible.
    """
    accounts = [a for a in builder.c.accounts if a.layer != -1] + [
        a for a in builder.c.accounts if a.layer == -1][:60]
    with path.open("w", newline="", encoding="utf-8") as fh:
        fh.write(f"# {CORPUS_BANNER}\n")
        fh.write("# SYNBANK LIMITED - CUSTOMER MASTER EXTRACT (LEA RESPONSE)\n")
        w = csv.writer(fh)
        w.writerow(["Account No", "Customer Name", "IFSC", "Registered Mobile",
                    "Email", "Address", "Account Opened", "Branch", "Cust ID"])
        for a in accounts:
            handle = a.holder.lower().replace(" ", ".")[:18]
            w.writerow([
                a.number, a.holder, a.ifsc,
                (a.registered_msisdn or "").replace("+91", ""),
                f"{handle}@synthmail.example",
                a.address or f"{a.city}, India",
                _local(a.opened).strftime("%d-%b-%Y") if a.opened else "",
                a.city.upper(), f"CU{abs(hash(a.number)) % 10**8:08d}",
            ])
    return path


# --- social ----------------------------------------------------------------


def write_social_export(events: list[SocialEvent], path: Path) -> Path:
    """Platform disclosure export: JSON, millisecond epochs, nested payload."""
    payload = {
        "_notice": CORPUS_BANNER,
        "export_type": "lawful_disclosure_response",
        "generated_at_ms": int(datetime(2026, 9, 1, tzinfo=UTC).timestamp() * 1000),
        "records": [
            {
                "handle": e.handle,
                "platform": e.platform,
                "ts_ms": int(e.occurred_at.timestamp() * 1000),
                "type": e.event_type,
                "channel": e.channel,
                "content": {"text": e.text, "media_hash": e.media_fingerprint},
                "identifiers": {"vpa": e.linked_vpa, "msisdn": e.linked_msisdn},
            }
            for e in sorted(events, key=lambda x: x.occurred_at)
        ],
    }
    path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return path


# --- orchestration ---------------------------------------------------------


def export_corpus(corpus: Corpus, outdir: Path, builder) -> dict[str, Path]:
    """Write the full evidence bundle an investigator would actually receive."""
    outdir.mkdir(parents=True, exist_ok=True)
    written: dict[str, Path] = {}

    # Split telecom records across two operators by subscriber.
    #
    # Background subscribers are deliberately mixed into both extracts. A real
    # operator response to a tower dump or a bulk request returns thousands of
    # uninvolved subscribers alongside the targets, and the detection rules must
    # pick the burner out of that crowd. An extract containing only suspicious
    # traffic would let every rule fire trivially and would prove nothing.
    background = [p.msisdn for p in builder.c.persons if p.role == "background"]
    half = len(background) // 2

    burner_set = set(builder.burner_msisdns)
    operator_a = (burner_set
                  | {builder.broker.msisdn, builder.handler.msisdn}
                  | set(background[:half]))
    operator_b = ({builder.victim.msisdn}
                  | {a.registered_msisdn for a in builder.layer1 if a.registered_msisdn}
                  | set(background[half:]))

    written["cdr_operator_a"] = write_cdr_airtel_style(
        corpus.calls, outdir / "CDR_OperatorA_LEA_Extract.csv", operator_a)
    written["cdr_operator_b"] = write_cdr_jio_style(
        corpus.calls, outdir / "cdr_operator_b_export.csv", operator_b)
    written["ipdr"] = write_ipdr(corpus.sessions, outdir / "IPDR_session_log.csv")

    # One statement per format, for the accounts that matter to the demo.
    written["statement_victim_pdf"] = write_statement_pdf(
        corpus.transactions, builder.victim_account.number,
        outdir / "Statement_Victim_CurrentAc.pdf", builder.victim_account.holder)
    written["statement_layer1_a"] = write_statement_synbank(
        corpus.transactions, builder.layer1[0].number,
        outdir / f"SYNBANK_stmt_{builder.layer1[0].number}.csv")
    written["statement_layer1_b"] = write_statement_split_columns(
        corpus.transactions, builder.layer1[1].number,
        outdir / f"acct_{builder.layer1[1].number}_stmt.csv")

    # Remaining mule accounts as one combined file, as a bank often returns.
    #
    # Ordinary salaried accounts are mixed in for the same reason background
    # subscribers are mixed into the CDR: FIN-01 (dormant -> hyperactive) and
    # FIN-02 (pass-through) must distinguish a mule from a customer who simply
    # received a large legitimate credit. A file of nothing but mules cannot
    # demonstrate that.
    legitimate = [a.number for a in builder.c.accounts if a.layer == -1][:60]
    others = ([a.number for a in builder.layer1[2:] + builder.layer2 + builder.aggregators]
              + legitimate)
    combined = [t for t in corpus.transactions if t.account in set(others)]
    by_account: dict[str, list[Transaction]] = defaultdict(list)
    for t in combined:
        by_account[t.account].append(t)
    path = outdir / "SYNBANK_bulk_response_multi_account.csv"
    with path.open("w", newline="", encoding="utf-8") as fh:
        fh.write(f"# {CORPUS_BANNER}\n")
        w = csv.writer(fh)
        w.writerow(["Account", "Txn Date", "Txn Time", "Description", "Ref",
                    "Amount", "Dr/Cr"])
        for acct, rows in by_account.items():
            for t in sorted(rows, key=lambda x: x.posted_at):
                w.writerow([acct, _local(t.posted_at).strftime("%d-%b-%y"),
                            _local(t.posted_at).strftime("%H:%M:%S"),
                            t.narration or t.channel, t.utr or "",
                            _inr(t.amount), "CR" if t.direction == "credit" else "DR"])
    written["statement_bulk"] = path

    written["kyc"] = write_kyc_master(
        builder, outdir / "SYNBANK_customer_master_LEA.csv")

    written["social"] = write_social_export(
        corpus.social, outdir / "platform_disclosure_response.json")
    return written
