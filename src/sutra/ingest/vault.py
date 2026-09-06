"""Evidence vault — hash on receipt, before anything else touches the file.

This is the single most important module in the product for legal purposes.

Section 63 of the Bharatiya Sakshya Adhiniyam 2023 replaced Section 65B of the
Indian Evidence Act and introduced a dual-certificate regime for secondary
electronic evidence. Part A must disclose the **hash value of the electronic
record**; Part B is an expert's declaration as to the technical particulars,
including the hash function used.

The operational consequence for this codebase: the SHA-256 must be computed on
the bytes exactly as received, *before* any parsing, decoding, normalisation, or
repair. If we hashed post-parse, the value in the certificate would not match a
re-hash of the seized original, and the exhibit would fail. Every downstream
record therefore carries a `source_id` that resolves to an entry here.

The vault is append-only by construction: `register` refuses to overwrite an
existing source_id, and stored files are written read-only.
"""

from __future__ import annotations

import hashlib
import json
import shutil
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from sutra.schema import SourceFile

CHUNK = 1 << 20  # 1 MiB; IPDR files are large and must not be read whole
HASH_ALGORITHM = "SHA-256"


def sha256_file(path: Path) -> tuple[str, int]:
    """Return (hex digest, size in bytes) streamed from disk.

    Streaming matters: an IPDR extract can be gigabytes, and reading it into
    memory to hash it would defeat the purpose of hashing before parsing.
    """
    digest = hashlib.sha256()
    size = 0
    with path.open("rb") as fh:
        while chunk := fh.read(CHUNK):
            digest.update(chunk)
            size += len(chunk)
    return digest.hexdigest(), size


class EvidenceIntegrityError(RuntimeError):
    """Raised when a stored artefact no longer matches its recorded hash."""


@dataclass
class EvidenceVault:
    """Append-only store of received evidence files and their hashes."""

    root: Path

    def __post_init__(self) -> None:
        self.root = Path(self.root)
        self.blobs.mkdir(parents=True, exist_ok=True)
        if not self.index_path.exists():
            self.index_path.write_text("{}", encoding="utf-8")

    # -- layout ---------------------------------------------------------

    @property
    def blobs(self) -> Path:
        return self.root / "blobs"

    @property
    def index_path(self) -> Path:
        return self.root / "index.json"

    # -- registration ---------------------------------------------------

    def register(
        self,
        path: Path,
        *,
        institution: str | None = None,
        kind: str = "unknown",
        notes: str = "",
    ) -> SourceFile:
        """Take custody of a file: hash it, copy it in, record the receipt.

        Order is deliberate and must not be rearranged — hash first, then copy,
        then verify the copy against the original digest.
        """
        path = Path(path)
        received_at = datetime.now(UTC)
        digest, size = sha256_file(path)  # (1) hash the bytes as received

        source_id = digest[:16]
        index = self._read_index()
        if source_id in index:
            return SourceFile(**index[source_id])  # idempotent: same bytes, same entry

        stored = self.blobs / f"{source_id}{path.suffix}"
        shutil.copy2(path, stored)  # (2) copy only after hashing

        verify, _ = sha256_file(stored)  # (3) prove the copy is faithful
        if verify != digest:
            stored.unlink(missing_ok=True)
            raise EvidenceIntegrityError(
                f"copy of {path.name} did not match source digest; not registered"
            )
        stored.chmod(0o444)

        record = SourceFile(
            source_id=source_id,
            filename=path.name,
            sha256=digest,
            size_bytes=size,
            received_at=received_at,
            institution=institution,
            kind=kind,  # type: ignore[arg-type]
            notes=notes,
        )
        index[source_id] = json.loads(record.model_dump_json())
        self._write_index(index)
        return record

    def update(self, source_id: str, **fields) -> SourceFile:
        """Record parse outcomes. Never touches `sha256`, `size_bytes`, or bytes."""
        immutable = {"sha256", "size_bytes", "source_id", "filename", "received_at"}
        if overlap := immutable & set(fields):
            raise EvidenceIntegrityError(f"refusing to mutate sealed fields: {sorted(overlap)}")
        index = self._read_index()
        if source_id not in index:
            raise KeyError(source_id)
        index[source_id].update(fields)
        self._write_index(index)
        return SourceFile(**index[source_id])

    # -- retrieval / audit ----------------------------------------------

    def get(self, source_id: str) -> SourceFile:
        return SourceFile(**self._read_index()[source_id])

    def blob_path(self, source_id: str) -> Path:
        matches = list(self.blobs.glob(f"{source_id}.*")) or list(
            self.blobs.glob(f"{source_id}")
        )
        if not matches:
            raise KeyError(f"no stored blob for {source_id}")
        return matches[0]

    def all(self) -> list[SourceFile]:
        return [SourceFile(**v) for v in self._read_index().values()]

    def verify(self, source_id: str) -> bool:
        """Re-hash the stored artefact and compare — the check a court makes."""
        current, _ = sha256_file(self.blob_path(source_id))
        return current == self.get(source_id).sha256

    def verify_all(self) -> dict[str, bool]:
        return {sf.source_id: self.verify(sf.source_id) for sf in self.all()}

    # -- internals ------------------------------------------------------

    def _read_index(self) -> dict:
        return json.loads(self.index_path.read_text(encoding="utf-8"))

    def _write_index(self, index: dict) -> None:
        tmp = self.index_path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(index, indent=2, default=str), encoding="utf-8")
        tmp.replace(self.index_path)  # atomic: never a half-written index
