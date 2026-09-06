"""Court-facing exhibit pack — Section 63, Bharatiya Sakshya Adhiniyam 2023.

Section 63 replaced Section 65B of the Indian Evidence Act and introduced a
dual-certificate regime for secondary electronic evidence:

  Part A  filed by the party producing the record. Must disclose the **hash
          value** of the electronic record — its unique digital fingerprint.
  Part B  a declaration signed by an expert as to the technical particulars,
          including the integrity of the record and the hash function used.

This module generates **Part A only**, pre-filled from hashes captured at
ingest. Part B is deliberately left as a signature block: it is a human
expert's declaration, and a tool that pretended to sign it would be producing a
false certificate. The generated document says so on its face.

Two rules govern what may appear here, both from AGENTS.md:

1. Inferred links are excluded by default. An identity assembled through a
   probabilistic match is an investigative lead; putting it in a court exhibit
   is how innocent people end up named in chargesheets.
2. Every assertion carries its provenance — source file, row, and the hash
   captured before parsing.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import mm
from reportlab.pdfgen import canvas as pdfcanvas

from sutra.case import Case

IST = timedelta(hours=5, minutes=30)
INK = colors.HexColor("#101418")
MUTED = colors.HexColor("#5b666d")
RULE = colors.HexColor("#b9c2c6")
FLAG = colors.HexColor("#9a2b22")


def _ist(dt: datetime) -> str:
    return (dt.astimezone(UTC) + IST).strftime("%d-%m-%Y %H:%M:%S IST")


class _Doc:
    """Thin layout helper — page breaks, headings, wrapped body text."""

    def __init__(self, path: Path, case_id: str) -> None:
        self.c = pdfcanvas.Canvas(str(path), pagesize=A4)
        self.w, self.h = A4
        self.case_id = case_id
        self.page = 0
        self._new_page()

    def _new_page(self) -> None:
        if self.page:
            self.c.showPage()
        self.page += 1
        self.c.setFont("Helvetica", 7)
        self.c.setFillColor(MUTED)
        self.c.drawString(18 * mm, self.h - 12 * mm,
                          f"SUTRA · case {self.case_id} · generated {_ist(datetime.now(UTC))}")
        self.c.drawRightString(self.w - 18 * mm, self.h - 12 * mm, f"Page {self.page}")
        self.c.setStrokeColor(RULE)
        self.c.line(18 * mm, self.h - 14 * mm, self.w - 18 * mm, self.h - 14 * mm)
        self.y = self.h - 22 * mm

    def space(self, mm_: float) -> None:
        self.y -= mm_ * mm
        if self.y < 22 * mm:
            self._new_page()

    def need(self, mm_: float) -> None:
        if self.y - mm_ * mm < 22 * mm:
            self._new_page()

    def heading(self, text: str, size: int = 12) -> None:
        self.need(14)
        self.c.setFont("Helvetica-Bold", size)
        self.c.setFillColor(INK)
        self.c.drawString(18 * mm, self.y, text)
        self.y -= (size + 4)

    def body(self, text: str, size: int = 8.5, indent: float = 18,
             colour=INK, leading: float = 4.1) -> None:
        self.c.setFont("Helvetica", size)
        self.c.setFillColor(colour)
        max_chars = int((self.w - (indent + 18) * mm) / (size * 0.5))
        words, line = text.split(), ""
        for word in words:
            candidate = f"{line} {word}".strip()
            if len(candidate) > max_chars:
                self.need(6)
                self.c.setFont("Helvetica", size)
                self.c.setFillColor(colour)
                self.c.drawString(indent * mm, self.y, line)
                self.y -= leading * mm
                line = word
            else:
                line = candidate
        if line:
            self.need(6)
            self.c.setFont("Helvetica", size)
            self.c.setFillColor(colour)
            self.c.drawString(indent * mm, self.y, line)
            self.y -= leading * mm

    def kv(self, key: str, value: str, size: int = 8.5) -> None:
        self.need(6)
        self.c.setFont("Helvetica-Bold", size)
        self.c.setFillColor(INK)
        self.c.drawString(18 * mm, self.y, key)
        self.c.setFont("Courier", size)
        self.c.setFillColor(MUTED)
        self.c.drawString(58 * mm, self.y, value[:88])
        self.y -= 4.6 * mm

    def hr(self) -> None:
        self.need(4)
        self.c.setStrokeColor(RULE)
        self.c.line(18 * mm, self.y, self.w - 18 * mm, self.y)
        self.y -= 4 * mm

    def save(self) -> None:
        self.c.save()


def build_exhibit_pack(case: Case, path: Path, *, include_leads: bool = False) -> Path:
    """Generate the Part A schedule plus a findings annexure.

    `include_leads` defaults to False: findings resting on inferred links are
    omitted from the court-facing document and reported only as a count, so an
    officer must consciously choose to include them.
    """
    path = Path(path)
    doc = _Doc(path, case.case_id)
    manifest = case.evidence_manifest()

    # --- title -------------------------------------------------------
    doc.heading("CERTIFICATE UNDER SECTION 63", 14)
    doc.heading("Bharatiya Sakshya Adhiniyam, 2023 — Part A", 10)
    doc.space(2)
    doc.body(
        "This schedule identifies the electronic records relied upon and states the "
        "hash value of each. Each hash was computed on the file as received, before "
        "any parsing, decoding or transformation was applied, and may be re-computed "
        "against the original to establish that the record is unaltered.",
        colour=MUTED)
    doc.space(2)
    doc.kv("Case", case.case_id)
    doc.kv("Records scheduled", str(len(manifest)))
    doc.kv("Hash function", "SHA-256")
    doc.kv("Generated", _ist(datetime.now(UTC)))
    doc.space(3)
    doc.hr()

    # --- Part A schedule ---------------------------------------------
    doc.heading("Schedule of electronic records", 11)
    doc.space(1)
    all_verified = True
    for i, row in enumerate(manifest, 1):
        doc.need(30)
        doc.c.setFont("Helvetica-Bold", 9)
        doc.c.setFillColor(INK)
        doc.c.drawString(18 * mm, doc.y, f"{i}.  {row['filename']}")
        doc.y -= 5 * mm
        doc.kv("SHA-256", str(row["sha256"]))
        doc.kv("Size", f"{row['size_bytes']:,} bytes")
        doc.kv("Received", str(row["received_at"]))
        doc.kv("Supplied by", str(row["institution"]))
        doc.kv("Records parsed", f"{row['rows_parsed']:,} (parser: {row['parser']})")
        verified = bool(row["verified"])
        all_verified &= verified
        doc.need(6)
        doc.c.setFont("Helvetica-Bold", 8.5)
        doc.c.setFillColor(INK if verified else FLAG)
        doc.c.drawString(18 * mm, doc.y, "Re-verification")
        doc.c.setFont("Courier", 8.5)
        doc.c.drawString(58 * mm, doc.y,
                         "hash re-computed and MATCHES" if verified
                         else "MISMATCH — DO NOT RELY ON THIS RECORD")
        doc.y -= 6 * mm

    doc.hr()
    doc.body(
        f"All {len(manifest)} records re-verified successfully at the time of generation."
        if all_verified else
        "WARNING: one or more records failed re-verification and must not be relied upon.",
        colour=INK if all_verified else FLAG)

    # --- Part B placeholder -------------------------------------------
    doc.space(4)
    doc.heading("Part B — expert declaration", 11)
    doc.body(
        "Part B is a declaration signed by a person occupying a responsible official "
        "position in relation to the operation of the device, or an expert, speaking to "
        "the technical particulars stated above. This document does NOT constitute Part "
        "B. It is generated by software and is unsigned; a competent person must review "
        "the particulars above and execute Part B separately.",
        colour=MUTED)
    doc.space(6)
    doc.c.setStrokeColor(RULE)
    for label, x in (("Signature", 18), ("Name and designation", 92), ("Date", 158)):
        doc.c.line(x * mm, doc.y, (x + 62 if x < 90 else x + 50) * mm, doc.y)
        doc.c.setFont("Helvetica", 7.5)
        doc.c.setFillColor(MUTED)
        doc.c.drawString(x * mm, doc.y - 4 * mm, label)

    # --- findings annexure --------------------------------------------
    if case.assessment is not None:
        doc._new_page()
        doc.heading("Annexure — analytical findings", 12)
        doc.body(
            "Each finding below states the rule applied, the observation, and the source "
            "record from which it derives. Findings resting on probabilistic (inferred) "
            "links are investigative leads and are excluded from this annexure.",
            colour=MUTED)
        doc.space(3)

        omitted = 0
        shown = 0
        for entry in case.assessment.ranked(limit=40):
            identity = entry.identity
            if not include_leads and identity is not None and not getattr(
                    identity, "court_safe", True):
                omitted += 1
                continue
            shown += 1
            doc.need(26)
            doc.hr()
            doc.c.setFont("Helvetica-Bold", 10)
            doc.c.setFillColor(INK)
            doc.c.drawString(18 * mm, doc.y, f"{entry.label or entry.entity}")
            doc.y -= 5 * mm
            doc.kv("Identifier", str(entry.entity))
            doc.kv("Assessment", f"score {entry.score} · {entry.best_confidence.value} · "
                                 f"{', '.join(sorted(d.value for d in entry.domains))}")
            doc.space(1)
            for finding in sorted(entry.findings, key=lambda f: -f.weight):
                doc.need(16)
                doc.c.setFont("Helvetica-Bold", 8.5)
                doc.c.setFillColor(INK)
                doc.c.drawString(20 * mm, doc.y, f"{finding.rule_id}  {finding.rule_name}")
                doc.y -= 4.4 * mm
                doc.body(finding.headline, indent=20, colour=INK)
                for ev in finding.evidence:
                    ref = f"[{ev.source_id or '—'}" + (f":{ev.row_ref}]" if ev.row_ref else "]")
                    doc.body(f"· {ev.description}  {ref}", size=7.5, indent=23, colour=MUTED,
                             leading=3.6)
                doc.space(1)

        doc.space(2)
        doc.hr()
        doc.body(f"{shown} entities scheduled." + (
            f" {omitted} further entities were omitted because their identity rests on a "
            f"probabilistic link; they are investigative leads and are recorded in the "
            f"case file, not in this annexure." if omitted else ""), colour=MUTED)

    doc.save()
    return path
