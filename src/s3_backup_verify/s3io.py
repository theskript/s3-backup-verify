from __future__ import annotations

import hashlib
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, TypeVar

from botocore.exceptions import BotoCoreError, ClientError

from .errors import AwsError, UsageError
from .manifest import MANIFEST_NAME, Manifest, parse_manifest, serialise
from .retry import call_with_retry, error_code

T = TypeVar("T")

_NOT_FOUND = frozenset({"NoSuchKey", "404", "NotFound"})
_CHUNK = 1024 * 1024
_PREFIX_HINT = "prefix must name a folder inside the bucket, for example s3://bucket/backups/site"


@dataclass(frozen=True)
class S3Location:
    bucket: str
    prefix: str


def parse_location(uri: str) -> S3Location:
    if not uri.startswith("s3://"):
        raise UsageError("target must look like s3://bucket/prefix")
    bucket, _, path = uri[len("s3://"):].partition("/")
    if not bucket:
        raise UsageError(f"bucket name is missing; {_PREFIX_HINT}")
    prefix = path.rstrip("/")
    if not prefix:
        raise UsageError(_PREFIX_HINT)
    if any(segment in ("", ".", "..") for segment in prefix.split("/")):
        raise UsageError(f"prefix contains an empty or relative segment: {prefix!r}")
    return S3Location(bucket, prefix)


class S3Store:
    """The only place that talks to boto3; every call goes through the retry policy."""

    def __init__(
        self,
        client: Any,
        location: S3Location,
        sleep: Callable[[float], None] | None = None,
    ) -> None:
        self._client = client
        self._bucket = location.bucket
        self._root = f"{location.prefix}/"
        self._sleep = sleep

    def _call(self, operation: str, attempt: Callable[[], T]) -> T:
        try:
            return call_with_retry(attempt, sleep=self._sleep)
        except ClientError as exc:
            raise AwsError(operation, error_code(exc)) from exc
        except BotoCoreError as exc:
            raise AwsError(operation, type(exc).__name__) from exc

    def _key(self, relative: str) -> str:
        return f"{self._root}{relative}"

    def list_objects(self) -> dict[str, int]:
        found: dict[str, int] = {}
        token: str | None = None
        while True:
            request: dict[str, Any] = {"Bucket": self._bucket, "Prefix": self._root}
            if token:
                request["ContinuationToken"] = token
            page = self._call(
                "ListObjectsV2",
                lambda request=request: self._client.list_objects_v2(**request),
            )
            for item in page.get("Contents", []):
                relative = item["Key"][len(self._root):]
                if relative and not relative.endswith("/"):
                    found[relative] = item["Size"]
            if not page.get("IsTruncated"):
                return dict(sorted(found.items()))
            token = page["NextContinuationToken"]

    def head_sha256(self, relative: str) -> str | None:
        response = self._call(
            "HeadObject",
            lambda: self._client.head_object(Bucket=self._bucket, Key=self._key(relative)),
        )
        return response.get("Metadata", {}).get("sha256")

    def read_bytes(self, relative: str) -> bytes | None:
        def attempt() -> bytes | None:
            try:
                response = self._client.get_object(Bucket=self._bucket, Key=self._key(relative))
                return response["Body"].read()
            except ClientError as exc:
                if error_code(exc) in _NOT_FOUND:
                    return None
                raise

        return self._call("GetObject", attempt)

    def read_manifest(self) -> Manifest | None:
        data = self.read_bytes(MANIFEST_NAME)
        return None if data is None else parse_manifest(data)

    def put_file(self, relative: str, path: Path, sha256: str) -> None:
        def attempt() -> None:
            with path.open("rb") as handle:
                self._client.put_object(
                    Bucket=self._bucket,
                    Key=self._key(relative),
                    Body=handle,
                    Metadata={"sha256": sha256},
                )

        self._call("PutObject", attempt)

    def put_manifest(self, manifest: Manifest) -> None:
        body = serialise(manifest)
        self._call(
            "PutObject",
            lambda: self._client.put_object(
                Bucket=self._bucket,
                Key=self._key(MANIFEST_NAME),
                Body=body,
                ContentType="application/json",
            ),
        )

    def download(self, relative: str, destination: Path) -> tuple[str, int] | None:
        def attempt() -> tuple[str, int] | None:
            try:
                response = self._client.get_object(Bucket=self._bucket, Key=self._key(relative))
            except ClientError as exc:
                if error_code(exc) in _NOT_FOUND:
                    return None
                raise
            digest = hashlib.sha256()
            size = 0
            with destination.open("wb") as handle:
                for chunk in response["Body"].iter_chunks(_CHUNK):
                    handle.write(chunk)
                    digest.update(chunk)
                    size += len(chunk)
            return digest.hexdigest(), size

        return self._call("GetObject", attempt)
