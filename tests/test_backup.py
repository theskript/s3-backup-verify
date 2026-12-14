from __future__ import annotations

import json

import pytest

from helpers import (
    BUCKET,
    LATER,
    PREFIX,
    SAMPLE_FILES,
    URI,
    all_keys,
    remote_manifest,
    run_cli,
    sha,
)

MANIFEST_KEY = f"{PREFIX}/manifest.json"


def test_backup_first_run_uploads_every_file_and_the_manifest(capsys, faulty, s3, source):
    code, out, err = run_cli(capsys, faulty, "backup", str(source), URI)
    assert code == 0, err
    expected = {f"{PREFIX}/{key}" for key in SAMPLE_FILES} | {MANIFEST_KEY}
    assert all_keys(s3) == expected


def test_backup_uploads_the_manifest_last(capsys, faulty, source):
    run_cli(capsys, faulty, "backup", str(source), URI)
    puts = faulty.calls_to("put_object")
    assert len(puts) == len(SAMPLE_FILES) + 1
    assert puts[-1] == MANIFEST_KEY


def test_backup_stores_the_sha256_as_object_metadata(capsys, s3, source):
    run_cli(capsys, s3, "backup", str(source), URI)
    head = s3.head_object(Bucket=BUCKET, Key=f"{PREFIX}/readme.txt")
    assert head["Metadata"]["sha256"] == sha(SAMPLE_FILES["readme.txt"])


def test_backup_writes_a_manifest_with_size_and_checksum_per_file(capsys, s3, source):
    run_cli(capsys, s3, "backup", str(source), URI)
    manifest = remote_manifest(s3)
    assert manifest["version"] == 1
    assert manifest["created"] == "2026-01-15T09:30:00Z"
    assert list(manifest["files"]) == sorted(SAMPLE_FILES)
    assert manifest["files"]["docs/guide.md"] == {
        "size": len(SAMPLE_FILES["docs/guide.md"]),
        "sha256": sha(SAMPLE_FILES["docs/guide.md"]),
    }


def test_backup_json_report_lists_what_was_uploaded(capsys, s3, source):
    code, out, _ = run_cli(capsys, s3, "backup", str(source), URI, "--json")
    report = json.loads(out)
    assert code == 0
    assert report["uploaded"] == sorted(SAMPLE_FILES)
    assert report["unchanged"] == []
    assert report["bytes_uploaded"] == sum(len(data) for data in SAMPLE_FILES.values())
    assert report["manifest_written"] is True


def test_backup_skips_files_that_have_not_changed(capsys, faulty, source):
    run_cli(capsys, faulty, "backup", str(source), URI)
    faulty.calls.clear()
    code, out, _ = run_cli(capsys, faulty, "backup", str(source), URI, "--json")
    assert code == 0
    assert faulty.calls_to("put_object") == []
    report = json.loads(out)
    assert report["uploaded"] == []
    assert report["unchanged"] == sorted(SAMPLE_FILES)
    assert report["manifest_written"] is False


def test_backup_second_run_leaves_the_manifest_untouched(capsys, s3, source):
    run_cli(capsys, s3, "backup", str(source), URI)
    first = remote_manifest(s3)
    run_cli(capsys, s3, "backup", str(source), URI, now=LATER)
    assert remote_manifest(s3) == first


def test_backup_uploads_a_changed_file_and_a_new_manifest(capsys, faulty, s3, source):
    run_cli(capsys, faulty, "backup", str(source), URI)
    faulty.calls.clear()
    (source / "docs" / "guide.md").write_bytes(b"# Guide v2\n")
    code, _, _ = run_cli(capsys, faulty, "backup", str(source), URI, now=LATER)
    assert code == 0
    assert faulty.calls_to("put_object") == [f"{PREFIX}/docs/guide.md", MANIFEST_KEY]
    body = s3.get_object(Bucket=BUCKET, Key=f"{PREFIX}/docs/guide.md")["Body"].read()
    assert body == b"# Guide v2\n"
    assert remote_manifest(s3)["files"]["docs/guide.md"]["sha256"] == sha(b"# Guide v2\n")


def test_backup_uploads_a_new_file(capsys, s3, backed_up):
    (backed_up / "extra.txt").write_bytes(b"new")
    code, out, _ = run_cli(capsys, s3, "backup", str(backed_up), URI, "--json")
    assert code == 0
    assert json.loads(out)["uploaded"] == ["extra.txt"]
    assert "extra.txt" in remote_manifest(s3)["files"]


def test_backup_keeps_a_file_remotely_after_it_is_removed_locally(capsys, faulty, s3, source):
    run_cli(capsys, faulty, "backup", str(source), URI)
    faulty.calls.clear()
    (source / "readme.txt").unlink()
    code, out, _ = run_cli(capsys, faulty, "backup", str(source), URI, "--json")
    assert code == 0
    assert json.loads(out)["removed_locally"] == ["readme.txt"]
    assert f"{PREFIX}/readme.txt" in all_keys(s3)
    assert "readme.txt" in remote_manifest(s3)["files"]


def test_backup_never_deletes_remote_objects(capsys, faulty, source):
    run_cli(capsys, faulty, "backup", str(source), URI)
    (source / "readme.txt").unlink()
    (source / "docs" / "guide.md").write_bytes(b"changed")
    run_cli(capsys, faulty, "backup", str(source), URI)
    assert faulty.calls_to("delete_object") == []
    assert faulty.calls_to("delete_objects") == []


def test_backup_uploads_again_an_object_that_vanished_from_the_bucket(capsys, s3, backed_up):
    s3.delete_object(Bucket=BUCKET, Key=f"{PREFIX}/readme.txt")
    code, out, _ = run_cli(capsys, s3, "backup", str(backed_up), URI, "--json")
    assert code == 0
    assert json.loads(out)["uploaded"] == ["readme.txt"]
    assert f"{PREFIX}/readme.txt" in all_keys(s3)


def test_backup_leaves_objects_outside_the_prefix_alone(capsys, s3, source):
    s3.put_object(Bucket=BUCKET, Key="other/keep.txt", Body=b"keep")
    run_cli(capsys, s3, "backup", str(source), URI)
    assert "other/keep.txt" in all_keys(s3)


@pytest.mark.parametrize(
    "target",
    [
        "s3://demo-bucket/",
        "s3://demo-bucket",
        "s3://demo-bucket//",
        "s3://demo-bucket/a//b",
        "s3://demo-bucket/a/../b",
        "s3:///backups",
        "demo-bucket/backups",
    ],
)
def test_backup_refuses_an_invalid_prefix(capsys, s3, source, target):
    code, out, err = run_cli(capsys, s3, "backup", str(source), target)
    assert code == 2
    assert out == ""
    assert err.startswith("error:")
    assert all_keys(s3) == set()


def test_backup_accepts_a_prefix_with_a_trailing_slash(capsys, s3, source):
    code, _, _ = run_cli(capsys, s3, "backup", str(source), URI + "/")
    assert code == 0
    assert f"{PREFIX}/readme.txt" in all_keys(s3)


def test_backup_refuses_an_empty_source(capsys, s3, tmp_path):
    empty = tmp_path / "empty"
    empty.mkdir()
    code, _, err = run_cli(capsys, s3, "backup", str(empty), URI)
    assert code == 2
    assert "no files" in err
    assert all_keys(s3) == set()


def test_backup_refuses_a_missing_source(capsys, s3, tmp_path):
    code, _, err = run_cli(capsys, s3, "backup", str(tmp_path / "nowhere"), URI)
    assert code == 2
    assert "not found" in err
    assert all_keys(s3) == set()


def test_backup_ignores_a_symlink_that_escapes_the_source(capsys, s3, source, tmp_path):
    outside = tmp_path / "outside.txt"
    outside.write_bytes(b"secret")
    (source / "escape.txt").symlink_to(outside)
    code, _, _ = run_cli(capsys, s3, "backup", str(source), URI)
    assert code == 0
    assert f"{PREFIX}/escape.txt" not in all_keys(s3)
    assert "escape.txt" not in remote_manifest(s3)["files"]


def test_backup_stops_when_the_remote_manifest_is_unreadable(capsys, s3, source):
    s3.put_object(Bucket=BUCKET, Key=MANIFEST_KEY, Body=b"not json")
    code, _, err = run_cli(capsys, s3, "backup", str(source), URI)
    assert code == 1
    assert "manifest" in err
    assert f"{PREFIX}/readme.txt" not in all_keys(s3)


def test_backup_uses_the_injected_clock_for_the_manifest(capsys, s3, source):
    run_cli(capsys, s3, "backup", str(source), URI, now=LATER)
    assert remote_manifest(s3)["created"] == "2026-01-16T09:30:00Z"
