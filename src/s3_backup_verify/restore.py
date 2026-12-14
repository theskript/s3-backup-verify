from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .errors import ProblemFound, UsageError
from .s3io import S3Store

_GOOD = ("restored", "would_restore")


@dataclass
class RestoreReport:
    results: dict[str, str]
    dry_run: bool

    @property
    def ok(self) -> bool:
        return all(status in _GOOD for status in self.results.values())

    def to_dict(self) -> dict[str, Any]:
        return {
            "command": "restore",
            "dry_run": self.dry_run,
            "ok": self.ok,
            "files": [{"key": key, "status": status} for key, status in self.results.items()],
        }

    def lines(self) -> list[str]:
        lines = [f"{status}  {key}" for key, status in self.results.items()]
        verdict = "ok" if self.ok else "problems found"
        if self.dry_run:
            lines.append(f"dry run: {verdict}; nothing was written")
        else:
            lines.append(f"restore: {verdict}")
        return lines


def run_restore(
    store: S3Store,
    dest: Path,
    *,
    dry_run: bool = False,
    force: bool = False,
) -> RestoreReport:
    manifest = store.read_manifest()
    if manifest is None:
        raise ProblemFound("manifest.json was not found under the prefix")
    if dest.exists() and not dest.is_dir():
        raise UsageError(f"destination is not a directory: {dest}")

    conflicts = {key for key in manifest.files if os.path.lexists(dest / key)}
    if conflicts and not force:
        pending = "would_restore" if dry_run else "not_restored"
        results = {key: "exists" if key in conflicts else pending for key in manifest.files}
        return RestoreReport(results, dry_run)
    if dry_run:
        return RestoreReport(dict.fromkeys(manifest.files, "would_restore"), dry_run)

    results: dict[str, str] = {}
    for key, entry in manifest.files.items():
        target = dest / key
        target.parent.mkdir(parents=True, exist_ok=True)
        part = target.with_name(target.name + ".part")
        try:
            outcome = store.download(key, part)
            if outcome is None:
                results[key] = "missing"
            elif outcome[0] != entry.sha256:
                results[key] = "checksum_mismatch"
            else:
                os.replace(part, target)
                results[key] = "restored"
        finally:
            part.unlink(missing_ok=True)
    return RestoreReport(results, dry_run)
