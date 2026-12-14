from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .errors import ProblemFound
from .manifest import MANIFEST_NAME, scan_directory
from .s3io import S3Store

STATUSES = ("ok", "missing", "extra", "size_mismatch", "checksum_mismatch")


@dataclass
class VerifyReport:
    results: dict[str, str]

    @property
    def counts(self) -> dict[str, int]:
        counts = dict.fromkeys(STATUSES, 0)
        for status in self.results.values():
            counts[status] += 1
        return counts

    @property
    def ok(self) -> bool:
        return all(status == "ok" for status in self.results.values())

    def to_dict(self) -> dict[str, Any]:
        return {
            "command": "verify",
            "ok": self.ok,
            "counts": self.counts,
            "objects": [{"key": key, "status": status} for key, status in self.results.items()],
        }

    def lines(self) -> list[str]:
        lines = [f"{status}  {key}" for key, status in self.results.items() if status != "ok"]
        summary = ", ".join(f"{count} {status}" for status, count in self.counts.items())
        lines.append(f"verify {'ok' if self.ok else 'failed'}: {summary}")
        return lines


def run_verify(store: S3Store, src: Path | None = None) -> VerifyReport:
    manifest = store.read_manifest()
    if manifest is None:
        raise ProblemFound("manifest.json was not found under the prefix")
    listing = store.list_objects()
    local = scan_directory(src) if src is not None else {}

    results: dict[str, str] = {}
    for key, entry in manifest.files.items():
        size = listing.get(key)
        if size is None:
            results[key] = "missing"
        elif size != entry.size:
            results[key] = "size_mismatch"
        elif store.head_sha256(key) != entry.sha256:
            results[key] = "checksum_mismatch"
        elif key in local and local[key].sha256 != entry.sha256:
            results[key] = "checksum_mismatch"
        else:
            results[key] = "ok"

    for key in listing:
        if key != MANIFEST_NAME and key not in manifest.files:
            results[key] = "extra"
    return VerifyReport(dict(sorted(results.items())))
