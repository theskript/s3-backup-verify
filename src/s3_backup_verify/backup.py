from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from .manifest import build_manifest, scan_directory
from .s3io import S3Store


@dataclass
class BackupReport:
    uploaded: list[str] = field(default_factory=list)
    unchanged: list[str] = field(default_factory=list)
    removed_locally: list[str] = field(default_factory=list)
    bytes_uploaded: int = 0
    manifest_written: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "command": "backup",
            "ok": True,
            "uploaded": self.uploaded,
            "unchanged": self.unchanged,
            "removed_locally": self.removed_locally,
            "bytes_uploaded": self.bytes_uploaded,
            "manifest_written": self.manifest_written,
        }

    def lines(self) -> list[str]:
        lines = [f"uploaded {key}" for key in self.uploaded]
        lines += [f"removed locally, kept remotely: {key}" for key in self.removed_locally]
        lines.append(
            f"backup complete: {len(self.uploaded)} uploaded, "
            f"{len(self.unchanged)} unchanged, {len(self.removed_locally)} removed locally"
        )
        return lines


def run_backup(src: Path, store: S3Store, now: Callable[[], datetime]) -> BackupReport:
    local = scan_directory(src)
    remote = store.read_manifest()
    previous = remote.files if remote else {}
    present = store.list_objects()

    report = BackupReport()
    for key, entry in local.items():
        if previous.get(key) == entry and present.get(key) == entry.size:
            report.unchanged.append(key)
            continue
        store.put_file(key, src / key, entry.sha256)
        report.uploaded.append(key)
        report.bytes_uploaded += entry.size

    report.removed_locally = sorted(key for key in previous if key not in local)

    if report.uploaded or remote is None:
        # Removed files stay listed because their remote objects are never deleted.
        merged = {**previous, **local}
        store.put_manifest(build_manifest(merged, now()))
        report.manifest_written = True
    return report
