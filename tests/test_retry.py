from __future__ import annotations

import pytest
from botocore.exceptions import ClientError

from helpers import (
    PREFIX,
    SECRET,
    URI,
    SleepRecorder,
    all_keys,
    client_error,
    run_cli,
)
from s3_backup_verify import retry
from s3_backup_verify.errors import AwsError
from s3_backup_verify.s3io import S3Store, parse_location


def flaky(failures, code="SlowDown", status=503):
    attempts = []

    def operation():
        attempts.append(1)
        if len(attempts) <= failures:
            raise client_error(code, "TestOperation", status)
        return "done"

    return operation, attempts


def test_retry_delays_are_half_one_and_two_seconds():
    assert retry.DELAYS == (0.5, 1.0, 2.0)
    assert retry.MAX_ATTEMPTS == 4


def test_a_successful_call_does_not_sleep():
    sleeps = SleepRecorder()
    operation, attempts = flaky(0)
    assert retry.call_with_retry(operation, sleep=sleeps) == "done"
    assert len(attempts) == 1
    assert sleeps.delays == []


def test_throttling_is_retried_until_the_call_succeeds():
    sleeps = SleepRecorder()
    operation, attempts = flaky(2)
    assert retry.call_with_retry(operation, sleep=sleeps) == "done"
    assert len(attempts) == 3
    assert sleeps.delays == [0.5, 1.0]


def test_exhausted_retries_sleep_exactly_half_one_and_two_seconds():
    sleeps = SleepRecorder()
    operation, attempts = flaky(10)
    with pytest.raises(ClientError):
        retry.call_with_retry(operation, sleep=sleeps)
    assert len(attempts) == 4
    assert sleeps.delays == [0.5, 1.0, 2.0]


def test_a_server_error_is_retried():
    sleeps = SleepRecorder()
    operation, attempts = flaky(1, code="InternalError", status=500)
    assert retry.call_with_retry(operation, sleep=sleeps) == "done"
    assert sleeps.delays == [0.5]


def test_a_throttling_code_with_a_client_error_status_is_retried():
    sleeps = SleepRecorder()
    operation, _ = flaky(1, code="ThrottlingException", status=400)
    assert retry.call_with_retry(operation, sleep=sleeps) == "done"
    assert sleeps.delays == [0.5]


def test_access_denied_fails_at_once_without_sleeping():
    sleeps = SleepRecorder()
    operation, attempts = flaky(10, code="AccessDenied", status=403)
    with pytest.raises(ClientError):
        retry.call_with_retry(operation, sleep=sleeps)
    assert len(attempts) == 1
    assert sleeps.delays == []


def test_errors_that_are_not_client_errors_are_not_retried():
    sleeps = SleepRecorder()
    attempts = []

    def operation():
        attempts.append(1)
        raise ValueError("bug")

    with pytest.raises(ValueError):
        retry.call_with_retry(operation, sleep=sleeps)
    assert len(attempts) == 1
    assert sleeps.delays == []


@pytest.mark.parametrize(
    ("code", "status", "expected"),
    [
        ("SlowDown", 503, True),
        ("Throttling", 400, True),
        ("InternalError", 500, True),
        ("ServiceUnavailable", 503, True),
        ("AccessDenied", 403, False),
        ("NoSuchBucket", 404, False),
        ("NoSuchKey", 404, False),
        ("InvalidAccessKeyId", 403, False),
    ],
)
def test_only_throttling_and_server_errors_are_retryable(code, status, expected):
    assert retry.is_retryable(client_error(code, "Op", status)) is expected


def test_the_store_retries_a_throttled_listing_and_then_succeeds(faulty, s3):
    sleeps = SleepRecorder()
    faulty.fail("list_objects_v2", "SlowDown", times=2, status=503)
    store = S3Store(faulty, parse_location(URI), sleep=sleeps)
    assert store.list_objects() == {}
    assert sleeps.delays == [0.5, 1.0]


def test_the_store_reports_the_error_code_once_retries_are_exhausted(faulty, s3):
    sleeps = SleepRecorder()
    faulty.fail("list_objects_v2", "SlowDown", times=10, status=503)
    store = S3Store(faulty, parse_location(URI), sleep=sleeps)
    with pytest.raises(AwsError) as caught:
        store.list_objects()
    assert caught.value.code == "SlowDown"
    assert sleeps.delays == [0.5, 1.0, 2.0]


def test_cli_retries_a_throttled_upload_and_then_succeeds(capsys, faulty, s3, source):
    sleeps = SleepRecorder()
    faulty.fail("put_object", "SlowDown", times=2, status=503)
    code, _, err = run_cli(capsys, faulty, "backup", str(source), URI, sleep=sleeps)
    assert code == 0, err
    assert sleeps.delays == [0.5, 1.0]
    assert f"{PREFIX}/manifest.json" in all_keys(s3)


def test_cli_exits_3_when_retries_are_exhausted(capsys, faulty, s3, source):
    sleeps = SleepRecorder()
    faulty.fail("put_object", "SlowDown", times=10, status=503)
    code, out, err = run_cli(capsys, faulty, "backup", str(source), URI, sleep=sleeps)
    assert code == 3
    assert out == ""
    assert "SlowDown" in err
    assert sleeps.delays == [0.5, 1.0, 2.0]
    assert f"{PREFIX}/manifest.json" not in all_keys(s3)


def test_cli_exits_3_at_once_for_access_denied_and_never_prints_credentials(capsys, faulty, source):
    sleeps = SleepRecorder()
    faulty.fail("put_object", "AccessDenied", times=1, status=403)
    code, out, err = run_cli(capsys, faulty, "backup", str(source), URI, sleep=sleeps)
    assert code == 3
    assert "AccessDenied" in err
    assert sleeps.delays == []
    assert faulty.calls_to("put_object") == [f"{PREFIX}/data/values.csv"]
    for text in (out, err):
        assert SECRET not in text
        assert "testing" not in text


def test_cli_exits_3_at_once_when_the_bucket_does_not_exist(capsys, s3, source):
    sleeps = SleepRecorder()
    code, _, err = run_cli(
        capsys, s3, "backup", str(source), "s3://no-such-bucket/backups/site", sleep=sleeps
    )
    assert code == 3
    assert "NoSuchBucket" in err
    assert sleeps.delays == []


def test_cli_retries_a_throttled_listing_during_verify(capsys, faulty, backed_up):
    sleeps = SleepRecorder()
    faulty.fail("list_objects_v2", "Throttling", times=1)
    code, _, _ = run_cli(capsys, faulty, "verify", URI, sleep=sleeps)
    assert code == 0
    assert sleeps.delays == [0.5]


def test_cli_exits_3_when_a_restore_download_is_denied(capsys, faulty, backed_up, tmp_path):
    faulty.fail("get_object", "AccessDenied", times=1, status=403)
    code, _, err = run_cli(capsys, faulty, "restore", URI, str(tmp_path / "restored"))
    assert code == 3
    assert "AccessDenied" in err
