from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path

from botocore.exceptions import ClientError

from s3_backup_verify.cli import main

BUCKET = "demo-bucket"
PREFIX = "backups/site"
URI = f"s3://{BUCKET}/{PREFIX}"
SECRET = "dummy-secret-for-tests"
FIXED_NOW = datetime(2026, 1, 15, 9, 30, 0, tzinfo=timezone.utc)
LATER = datetime(2026, 1, 16, 9, 30, 0, tzinfo=timezone.utc)

SAMPLE_FILES = {
    "readme.txt": b"hello\n",
    "docs/guide.md": b"# Guide\n",
    "docs/notes/todo.txt": b"one\ntwo\n",
    "data/values.csv": b"a,b\n1,2\n",
}


def write_tree(root: Path, files: dict[str, bytes]) -> None:
    for relative, data in files.items():
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def client_error(code: str, operation: str, status: int = 400) -> ClientError:
    return ClientError(
        {
            "Error": {"Code": code, "Message": "simulated"},
            "ResponseMetadata": {"HTTPStatusCode": status},
        },
        operation,
    )


class SleepRecorder:
    def __init__(self) -> None:
        self.delays: list[float] = []

    def __call__(self, seconds: float) -> None:
        self.delays.append(seconds)


class FaultyClient:
    def __init__(self, inner) -> None:
        self._inner = inner
        self._faults: dict[str, list[tuple[str, int]]] = {}
        self.calls: list[tuple[str, str | None]] = []

    def fail(self, method: str, code: str, *, times: int = 1, status: int = 400) -> None:
        self._faults.setdefault(method, []).extend([(code, status)] * times)

    def calls_to(self, method: str) -> list[str | None]:
        return [key for name, key in self.calls if name == method]

    def __getattr__(self, name: str):
        attribute = getattr(self._inner, name)
        if not callable(attribute):
            return attribute

        def wrapper(*args, **kwargs):
            self.calls.append((name, kwargs.get("Key")))
            queue = self._faults.get(name)
            if queue:
                code, status = queue.pop(0)
                raise client_error(code, name, status)
            return attribute(*args, **kwargs)

        return wrapper


def run_cli(capsys, client, *argv, sleep=None, now=None):
    code = main(
        list(argv),
        client_factory=lambda: client,
        sleep=sleep if sleep is not None else SleepRecorder(),
        now=lambda: now or FIXED_NOW,
    )
    captured = capsys.readouterr()
    return code, captured.out, captured.err


def all_keys(client) -> set[str]:
    page = client.list_objects_v2(Bucket=BUCKET)
    return {item["Key"] for item in page.get("Contents", [])}


def remote_manifest(client) -> dict:
    body = client.get_object(Bucket=BUCKET, Key=f"{PREFIX}/manifest.json")["Body"].read()
    return json.loads(body)


def object_statuses(out: str) -> dict[str, str]:
    return {item["key"]: item["status"] for item in json.loads(out)["objects"]}


def restore_statuses(out: str) -> dict[str, str]:
    return {item["key"]: item["status"] for item in json.loads(out)["files"]}
