from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from .errors import ProblemFound, UsageError

MANIFEST_NAME = "manifest.json"
MANIFEST_VERSION = 1

_SHA256 = re.compile(r"[0-9a-f]{64}")
_CHUNK = 1024 * 1024


@dataclass(frozen=True)
class FileEntry:
    size: int
    sha256: str


@dataclass
class Manifest:
    created: str
    files: dict[str, FileEntry]


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(_CHUNK):
            digest.update(chunk)
    return digest.hexdigest()


def format_timestamp(moment: datetime) -> str:
    utc = moment.astimezone(timezone.utc).replace(microsecond=0)
    return utc.isoformat().replace("+00:00", "Z")


def _walk(directory: Path, root: Path):
    for entry in sorted(directory.iterdir(), key=lambda item: item.name):
        if entry.is_symlink():
            target = entry.resolve()
            if target.is_relative_to(root) and target.is_file():
                yield entry
        elif entry.is_dir():
            yield from _walk(entry, root)
        elif entry.is_file():
            yield entry


def scan_directory(src: Path) -> dict[str, FileEntry]:
    if not src.is_dir():
        raise UsageError(f"source directory not found: {src}")
    root = src.resolve()
    files: dict[str, FileEntry] = {}
    for path in _walk(src, root):
        key = path.relative_to(src).as_posix()
        files[key] = FileEntry(path.stat().st_size, sha256_file(path))
    if not files:
        raise UsageError(f"source directory contains no files: {src}")
    if MANIFEST_NAME in files:
        raise UsageError(f"source contains a top-level {MANIFEST_NAME}, which would collide with the manifest")
    return dict(sorted(files.items()))


def build_manifest(files: dict[str, FileEntry], created: datetime) -> Manifest:
    return Manifest(created=format_timestamp(created), files=dict(sorted(files.items())))


def serialise(manifest: Manifest) -> bytes:
    document = {
        "version": MANIFEST_VERSION,
        "created": manifest.created,
        "files": {
            key: {"size": entry.size, "sha256": entry.sha256}
            for key, entry in manifest.files.items()
        },
    }
    return (json.dumps(document, indent=2) + "\n").encode("utf-8")


def _check_key(key: str) -> None:
    parts = key.split("/")
    unsafe = (
        not key
        or key.startswith("/")
        or "\\" in key
        or key == MANIFEST_NAME
        or any(part in ("", ".", "..") for part in parts)
    )
    if unsafe:
        raise ProblemFound(f"manifest.json lists an unsafe path: {key!r}")


def parse_manifest(data: bytes) -> Manifest:
    try:
        document = json.loads(data)
    except ValueError as exc:
        raise ProblemFound("manifest.json is not valid JSON") from exc
    if not isinstance(document, dict) or document.get("version") != MANIFEST_VERSION:
        raise ProblemFound("manifest.json has an unsupported version")
    created = document.get("created")
    files = document.get("files")
    if not isinstance(created, str) or not isinstance(files, dict):
        raise ProblemFound("manifest.json is missing created or files")
    parsed: dict[str, FileEntry] = {}
    for key, raw in files.items():
        _check_key(key)
        if not isinstance(raw, dict):
            raise ProblemFound(f"manifest.json entry is not an object: {key!r}")
        size = raw.get("size")
        digest = raw.get("sha256")
        if isinstance(size, bool) or not isinstance(size, int) or size < 0:
            raise ProblemFound(f"manifest.json has an invalid size for {key!r}")
        if not isinstance(digest, str) or not _SHA256.fullmatch(digest):
            raise ProblemFound(f"manifest.json has an invalid sha256 for {key!r}")
        parsed[key] = FileEntry(size, digest)
    return Manifest(created=created, files=parsed)
