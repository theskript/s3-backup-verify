from __future__ import annotations

import time
from collections.abc import Callable
from typing import TypeVar

from botocore.exceptions import ClientError

T = TypeVar("T")

DELAYS = (0.5, 1.0, 2.0)
MAX_ATTEMPTS = len(DELAYS) + 1

RETRYABLE_CODES = frozenset(
    {
        "Throttling",
        "ThrottlingException",
        "ThrottledException",
        "RequestThrottled",
        "RequestLimitExceeded",
        "TooManyRequestsException",
        "ProvisionedThroughputExceededException",
        "SlowDown",
        "ServiceUnavailable",
        "InternalError",
    }
)


def error_code(exc: ClientError) -> str:
    return str(exc.response.get("Error", {}).get("Code", "Unknown"))


def http_status(exc: ClientError) -> int:
    return int(exc.response.get("ResponseMetadata", {}).get("HTTPStatusCode", 0))


def is_retryable(exc: ClientError) -> bool:
    return error_code(exc) in RETRYABLE_CODES or http_status(exc) >= 500


def call_with_retry(
    operation: Callable[[], T],
    sleep: Callable[[float], None] | None = None,
    delays: tuple[float, ...] = DELAYS,
) -> T:
    pause = sleep if sleep is not None else time.sleep
    for delay in delays:
        try:
            return operation()
        except ClientError as exc:
            if not is_retryable(exc):
                raise
        pause(delay)
    return operation()
