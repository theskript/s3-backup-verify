from __future__ import annotations

import json
import os
import re
import shutil
import socket
import subprocess
import sys
from pathlib import Path

import pytest

from helpers import (
    BUCKET,
    PREFIX,
    SECRET,
    URI,
    SleepRecorder,
    all_keys,
    remote_manifest,
    run_cli,
)
from s3_backup_verify.cli import main


def console_script() -> str:
    search = f"{Path(sys.executable).parent}{os.pathsep}{os.environ.get('PATH', '')}"
    found = shutil.which("s3-backup-verify", path=search)
    if found is None:
        pytest.skip("the s3-backup-verify console script is not installed")
    return found


def test_exit_code_0_when_a_backup_verify_and_restore_succeed(capsys, s3, source, tmp_path):
    assert run_cli(capsys, s3, "backup", str(source), URI)[0] == 0
    assert run_cli(capsys, s3, "verify", str(source), URI)[0] == 0
    assert run_cli(capsys, s3, "restore", URI, str(tmp_path / "restored"))[0] == 0


def test_exit_code_1_when_verify_finds_a_problem(capsys, s3, backed_up):
    s3.delete_object(Bucket=BUCKET, Key=f"{PREFIX}/readme.txt")
    assert run_cli(capsys, s3, "verify", URI)[0] == 1


def test_exit_code_1_when_restore_finds_a_problem(capsys, s3, backed_up, tmp_path):
    dest = tmp_path / "restored"
    dest.mkdir()
    (dest / "readme.txt").write_bytes(b"mine")
    assert run_cli(capsys, s3, "restore", URI, str(dest))[0] == 1


def test_exit_code_2_when_no_command_is_given(capsys, s3):
    code, out, err = run_cli(capsys, s3)
    assert code == 2
    assert out == ""
    assert "usage:" in err


def test_exit_code_2_for_an_unknown_command(capsys, s3):
    code, _, err = run_cli(capsys, s3, "synchronise")
    assert code == 2
    assert "error:" in err


def test_exit_code_2_when_arguments_are_missing(capsys, s3):
    assert run_cli(capsys, s3, "backup", "only-one-argument")[0] == 2


def test_exit_code_2_for_a_prefix_that_is_not_a_folder(capsys, s3, source):
    assert run_cli(capsys, s3, "backup", str(source), "s3://demo-bucket/")[0] == 2


def test_exit_code_3_for_an_aws_error(capsys, s3, source):
    code, _, err = run_cli(capsys, s3, "backup", str(source), "s3://no-such-bucket/backups/site")
    assert code == 3
    assert err.startswith("error: AWS error NoSuchBucket")


def test_help_exits_with_0_and_describes_the_commands(capsys, s3):
    code, out, _ = run_cli(capsys, s3, "--help")
    assert code == 0
    for command in ("backup", "verify", "restore"):
        assert command in out


def test_errors_go_to_stderr_and_leave_stdout_empty(capsys, s3, tmp_path):
    code, out, err = run_cli(capsys, s3, "backup", str(tmp_path / "nowhere"), URI)
    assert code == 2
    assert out == ""
    assert err.startswith("error:")


def test_backup_json_output_has_the_documented_keys(capsys, s3, source):
    _, out, _ = run_cli(capsys, s3, "backup", str(source), URI, "--json")
    assert set(json.loads(out)) == {
        "command",
        "ok",
        "uploaded",
        "unchanged",
        "removed_locally",
        "bytes_uploaded",
        "manifest_written",
    }


def test_backup_text_output_names_each_uploaded_file(capsys, s3, source):
    _, out, _ = run_cli(capsys, s3, "backup", str(source), URI)
    assert "uploaded readme.txt" in out
    assert "backup complete: 4 uploaded, 0 unchanged, 0 removed locally" in out


def test_main_builds_its_own_client_and_clock_when_none_are_injected(capsys, s3, source):
    code = main(["backup", str(source), URI], sleep=SleepRecorder())
    capsys.readouterr()
    assert code == 0
    created = remote_manifest(s3)["created"]
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z", created)
    assert f"{PREFIX}/readme.txt" in all_keys(s3)


def test_the_console_script_exits_2_for_an_invalid_prefix(source):
    result = subprocess.run(
        [console_script(), "backup", str(source), "s3://demo-bucket/"],
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert result.returncode == 2
    assert "prefix" in result.stderr


def test_the_console_script_prints_help_and_exits_0():
    result = subprocess.run(
        [console_script(), "--help"], capture_output=True, text=True, timeout=60
    )
    assert result.returncode == 0
    assert "s3-backup-verify" in result.stdout


def test_tests_use_dummy_credentials_and_a_fixed_region():
    assert os.environ["AWS_ACCESS_KEY_ID"] == "testing"
    assert os.environ["AWS_SECRET_ACCESS_KEY"] == SECRET
    assert os.environ["AWS_DEFAULT_REGION"] == "us-east-1"
    assert "AWS_PROFILE" not in os.environ


def test_network_connections_are_blocked_during_tests():
    with pytest.raises(RuntimeError):
        socket.create_connection(("192.0.2.1", 443), timeout=1)
