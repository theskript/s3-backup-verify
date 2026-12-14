from __future__ import annotations

import json

from helpers import (
    BUCKET,
    LATER,
    PREFIX,
    SAMPLE_FILES,
    URI,
    restore_statuses,
    run_cli,
    sha,
)


def test_restore_writes_every_file_listed_in_the_manifest(capsys, s3, backed_up, tmp_path):
    dest = tmp_path / "restored"
    code, _, err = run_cli(capsys, s3, "restore", URI, str(dest))
    assert code == 0, err
    for key, data in SAMPLE_FILES.items():
        assert (dest / key).read_bytes() == data


def test_restore_json_lists_a_status_per_file(capsys, s3, backed_up, tmp_path):
    code, out, _ = run_cli(capsys, s3, "restore", URI, str(tmp_path / "restored"), "--json")
    report = json.loads(out)
    assert code == 0
    assert report["command"] == "restore"
    assert report["dry_run"] is False
    assert restore_statuses(out) == dict.fromkeys(sorted(SAMPLE_FILES), "restored")


def test_restore_dry_run_writes_nothing(capsys, s3, backed_up, tmp_path):
    dest = tmp_path / "restored"
    code, out, _ = run_cli(capsys, s3, "restore", URI, str(dest), "--dry-run")
    assert code == 0
    assert not dest.exists()
    assert "would_restore  readme.txt" in out
    assert "nothing was written" in out


def test_restore_dry_run_leaves_an_existing_directory_empty(capsys, s3, backed_up, tmp_path):
    dest = tmp_path / "restored"
    dest.mkdir()
    run_cli(capsys, s3, "restore", URI, str(dest), "--dry-run")
    assert list(dest.iterdir()) == []


def test_restore_dry_run_downloads_no_file_contents(capsys, faulty, backed_up, tmp_path):
    run_cli(capsys, faulty, "restore", URI, str(tmp_path / "restored"), "--dry-run")
    assert faulty.calls_to("get_object") == [f"{PREFIX}/manifest.json"]


def test_restore_refuses_to_overwrite_an_existing_file(capsys, s3, backed_up, tmp_path):
    dest = tmp_path / "restored"
    dest.mkdir()
    (dest / "readme.txt").write_bytes(b"mine")
    code, out, _ = run_cli(capsys, s3, "restore", URI, str(dest), "--json")
    statuses = restore_statuses(out)
    assert code == 1
    assert (dest / "readme.txt").read_bytes() == b"mine"
    assert statuses["readme.txt"] == "exists"
    assert statuses["docs/guide.md"] == "not_restored"
    assert not (dest / "docs").exists()


def test_restore_dry_run_reports_a_file_that_would_be_overwritten(capsys, s3, backed_up, tmp_path):
    dest = tmp_path / "restored"
    dest.mkdir()
    (dest / "readme.txt").write_bytes(b"mine")
    code, out, _ = run_cli(capsys, s3, "restore", URI, str(dest), "--dry-run", "--json")
    assert code == 1
    assert restore_statuses(out)["readme.txt"] == "exists"
    assert restore_statuses(out)["docs/guide.md"] == "would_restore"


def test_restore_force_overwrites_an_existing_file(capsys, s3, backed_up, tmp_path):
    dest = tmp_path / "restored"
    dest.mkdir()
    (dest / "readme.txt").write_bytes(b"mine")
    code, _, _ = run_cli(capsys, s3, "restore", URI, str(dest), "--force")
    assert code == 0
    assert (dest / "readme.txt").read_bytes() == SAMPLE_FILES["readme.txt"]


def test_restore_detects_an_object_whose_content_was_corrupted(capsys, s3, backed_up, tmp_path):
    key = "readme.txt"
    s3.put_object(
        Bucket=BUCKET,
        Key=f"{PREFIX}/{key}",
        Body=b"HELLO\n",
        Metadata={"sha256": sha(SAMPLE_FILES[key])},
    )
    dest = tmp_path / "restored"
    code, out, _ = run_cli(capsys, s3, "restore", URI, str(dest), "--json")
    statuses = restore_statuses(out)
    assert code == 1
    assert statuses[key] == "checksum_mismatch"
    assert statuses["docs/guide.md"] == "restored"
    assert not (dest / key).exists()
    assert list(dest.rglob("*.part")) == []


def test_restore_keeps_an_existing_file_when_the_download_is_corrupted(capsys, s3, backed_up, tmp_path):
    key = "readme.txt"
    s3.put_object(Bucket=BUCKET, Key=f"{PREFIX}/{key}", Body=b"HELLO\n")
    dest = tmp_path / "restored"
    dest.mkdir()
    (dest / key).write_bytes(b"mine")
    code, _, _ = run_cli(capsys, s3, "restore", URI, str(dest), "--force")
    assert code == 1
    assert (dest / key).read_bytes() == b"mine"


def test_restore_reports_an_object_missing_from_the_bucket(capsys, s3, backed_up, tmp_path):
    s3.delete_object(Bucket=BUCKET, Key=f"{PREFIX}/readme.txt")
    code, out, _ = run_cli(capsys, s3, "restore", URI, str(tmp_path / "restored"), "--json")
    assert code == 1
    assert restore_statuses(out)["readme.txt"] == "missing"


def test_restore_brings_back_a_file_that_was_removed_locally(capsys, s3, backed_up, tmp_path):
    (backed_up / "readme.txt").unlink()
    run_cli(capsys, s3, "backup", str(backed_up), URI, now=LATER)
    dest = tmp_path / "restored"
    code, _, _ = run_cli(capsys, s3, "restore", URI, str(dest))
    assert code == 0
    assert (dest / "readme.txt").read_bytes() == SAMPLE_FILES["readme.txt"]


def test_restore_refuses_a_destination_that_is_a_file(capsys, s3, backed_up, tmp_path):
    dest = tmp_path / "restored"
    dest.write_bytes(b"not a folder")
    code, _, err = run_cli(capsys, s3, "restore", URI, str(dest))
    assert code == 2
    assert "not a directory" in err


def test_restore_refuses_a_manifest_that_lists_a_path_outside_the_destination(capsys, s3, backed_up, tmp_path):
    document = {
        "version": 1,
        "created": "2026-01-15T09:30:00Z",
        "files": {"../evil.txt": {"size": 1, "sha256": sha(b"x")}},
    }
    s3.put_object(Bucket=BUCKET, Key=f"{PREFIX}/manifest.json", Body=json.dumps(document).encode())
    dest = tmp_path / "restored"
    code, _, err = run_cli(capsys, s3, "restore", URI, str(dest))
    assert code == 1
    assert "unsafe" in err
    assert not (tmp_path / "evil.txt").exists()


def test_restore_fails_when_there_is_no_manifest(capsys, s3, tmp_path):
    code, _, err = run_cli(capsys, s3, "restore", URI, str(tmp_path / "restored"))
    assert code == 1
    assert "manifest" in err
