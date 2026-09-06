"""Case assembly — the pipeline from received files to a scored assessment.

This is the seam the API and the CLI both sit on:

    files -> vault (hash on receipt) -> detect + parse -> normalise -> enrich
          -> RuleContext -> rule engine -> Assessment

Nothing downstream of the vault can observe a record whose provenance is
unknown, and nothing upstream of the rule engine knows what a rule is.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from sutra.entities import identity_index, resolve_identities
from sutra.ingest.enrich import enrich
from sutra.ingest.parsers import parse_file
from sutra.ingest.vault import EvidenceVault
from sutra.rules.context import RuleContext
from sutra.rules.engine import Assessment, evaluate, rollup_to_identities
from sutra.schema import (
    AccountProfile,
    CallRecord,
    DataSession,
    SocialEvent,
    SourceFile,
    Transaction,
)


@dataclass
class Case:
    """One investigation: its evidence, its records, and its assessment."""

    case_id: str
    vault: EvidenceVault
    ctx: RuleContext = field(default_factory=RuleContext)
    assessment: Assessment | None = None
    identities: list = field(default_factory=list)

    #: files that were received but which no parser could claim
    unparsed: list[SourceFile] = field(default_factory=list)

    # -- ingestion -------------------------------------------------------

    def ingest(self, path: Path, *, institution: str | None = None) -> SourceFile:
        """Take custody of one evidence file and fold its records into the case."""
        source = self.vault.register(Path(path), institution=institution)
        records, parser_name = parse_file(self.vault.blob_path(source.source_id),
                                          source.source_id)
        if parser_name is None:
            self.unparsed.append(source)
            return self.vault.update(source.source_id, notes="no parser matched")

        for record in records:
            match record:
                case CallRecord():
                    self.ctx.calls.append(record)
                case DataSession():
                    self.ctx.sessions.append(record)
                case Transaction():
                    self.ctx.transactions.append(record)
                case SocialEvent():
                    self.ctx.social.append(record)
                case AccountProfile():
                    self.ctx.profiles.append(record)

        updated = self.vault.update(source.source_id, parser=parser_name,
                                    rows_parsed=len(records))
        self.ctx.sources[source.source_id] = updated
        return updated

    def ingest_directory(self, directory: Path) -> list[SourceFile]:
        return [self.ingest(p) for p in sorted(Path(directory).iterdir())
                if p.is_file() and not p.name.startswith(".")]

    # -- analysis --------------------------------------------------------

    def analyse(self) -> Assessment:
        """Enrich, then run the rule library. Safe to call repeatedly."""
        transactions, prior = enrich(self.ctx.transactions)
        self.ctx.transactions = transactions
        self.ctx.prior_case_identifiers |= prior
        self.ctx.__dict__.pop("txns_by_account", None)  # drop stale cached index

        raw = evaluate(self.ctx)
        # Resolve identities, then re-key the assessment by actor rather than
        # by identifier so cross-domain scoring can engage.
        self.identities = resolve_identities(self.ctx)
        self.assessment = rollup_to_identities(raw, identity_index(self.identities))
        return self.assessment

    # -- reporting -------------------------------------------------------

    def evidence_manifest(self) -> list[dict[str, object]]:
        """The Section 63 BSA Part A schedule, in table form.

        Each row is an electronic record and the hash captured when it was
        received. `verified` re-computes the hash now — the same operation a
        court performs against the seized original.
        """
        return [
            {
                "source_id": sf.source_id,
                "filename": sf.filename,
                "sha256": sf.sha256,
                "algorithm": "SHA-256",
                "size_bytes": sf.size_bytes,
                "received_at": sf.received_at.isoformat(),
                "institution": sf.institution or "not stated",
                "parser": sf.parser or "none",
                "rows_parsed": sf.rows_parsed,
                "verified": self.vault.verify(sf.source_id),
            }
            for sf in sorted(self.vault.all(), key=lambda s: s.filename)
        ]


def load_case(case_id: str, evidence_dir: Path, vault_dir: Path) -> Case:
    """Build a case from a directory of evidence files and analyse it."""
    case = Case(case_id=case_id, vault=EvidenceVault(Path(vault_dir)))
    case.ingest_directory(Path(evidence_dir))
    case.analyse()
    return case
