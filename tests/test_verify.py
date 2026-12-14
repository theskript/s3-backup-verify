from __future__ import annotations

import json

from helpers import (
    BUCKET,
    PREFIX,
    SAMPLE_FILES,
    URI,
    object_statuses,
    run_cli,
    sha,
)


def verify_json(capsys, client, *args):
    code, out, err = run_cli(capsys, client, "verify", *args, "--json")
    return code, out, err


def test_verify_reports_ok_for_a_clean_backup(capsys, s3, backed_up):
    code, out, _ = run_cli(capsys, s3, "verify", URI)
    assert code == 0
    assert "verify ok" in out


def test_verify_json_has_counts_and_one_entry_per_object(capsys, s3, backed_up):
    code, out, _ = verify_json(capsys, s3, URI)
    report = json.loads(out)
    assert code == 0
    assert report["command"] == "verify"
    assert report["ok"] is True
    assert report["counts"] == {
        "ok": len(SAMPLE_FILES),
        "missing": 0,
        "extra": 0,
        "size_mismatch": 0,
        "checksum_mismatch": 0,
    }
    assert [item["key"] for item in report["objects"]] == sorted(SAMPLE_FILES)


def test_verify_reports_an_object_missing_from_the_bucket(capsys, s3, backed_up):
    s3.delete_object(Bucket=BUCKET, Key=f"{PREFIX}/docs/guide.md")
    code, out, _ = verify_json(capsys, s3, URI)
    statuses = object_statuses(out)
    assert code == 1
    assert statuses["docs/guide.md"] == "missing"
    assert statuses["readme.txt"] == "ok"


def test_verify_reports_an_object_that_is_not_in_the_manifest(capsys, s3, backed_up):
    s3.put_object(Bucket=BUCKET, Key=f"{PREFIX}/stray.bin", Body=b"x")
    code, out, _ = verify_json(capsys, s3, URI)
    assert code == 1
    assert object_statuses(out)["stray.bin"] == "extra"


def test_verify_does_not_list_the_manifest_as_extra(capsys, s3, backed_up):
    _, out, _ = verify_json(capsys, s3, URI)
    assert "manifest.json" not in object_statuses(out)


def test_verify_reports_a_size_mismatch(capsys, s3, backed_up):
    key = "docs/guide.md"
    s3.put_object(
        Bucket=BUCKET,
        Key=f"{PREFIX}/{key}",
        Body=b"short",
        Metadata={"sha256": sha(SAMPLE_FILES[key])},
    )
    code, out, _ = verify_json(capsys, s3, URI)
    assert code == 1
    assert object_statuses(out)[key] == "size_mismatch"


def test_verify_reports_a_checksum_mismatch_when_the_stored_checksum_differs(capsys, s3, backed_up):
    key = "docs/guide.md"
    s3.put_object(
        Bucket=BUCKET,
        Key=f"{PREFIX}/{key}",
        Body=b"X" * len(SAMPLE_FILES[key]),
        Metadata={"sha256": sha(b"something else")},
    )
    code, out, _ = verify_json(capsys, s3, URI)
    assert code == 1
    assert object_statuses(out)[key] == "checksum_mismatch"


def test_verify_reports_a_checksum_mismatch_when_the_stored_checksum_is_missing(capsys, s3, backed_up):
    key = "readme.txt"
    s3.put_object(Bucket=BUCKET, Key=f"{PREFIX}/{key}", Body=b"X" * len(SAMPLE_FILES[key]))
    code, out, _ = verify_json(capsys, s3, URI)
    assert code == 1
    assert object_statuses(out)[key] == "checksum_mismatch"


def test_verify_against_the_local_source_is_ok_when_nothing_changed(capsys, s3, backed_up):
    code, out, _ = verify_json(capsys, s3, str(backed_up), URI)
    assert code == 0
    assert json.loads(out)["ok"] is True


def test_verify_against_the_local_source_finds_a_changed_file(capsys, s3, backed_up):
    (backed_up / "readme.txt").write_bytes(b"HELLO\n")
    code, out, _ = verify_json(capsys, s3, str(backed_up), URI)
    assert code == 1
    assert object_statuses(out)["readme.txt"] == "checksum_mismatch"


def test_verify_without_a_source_does_not_notice_local_changes(capsys, s3, backed_up):
    (backed_up / "readme.txt").write_bytes(b"HELLO\n")
    code, _, _ = run_cli(capsys, s3, "verify", URI)
    assert code == 0


def test_verify_against_the_local_source_accepts_a_file_removed_locally(capsys, s3, backed_up):
    (backed_up / "readme.txt").unlink()
    code, out, _ = verify_json(capsys, s3, str(backed_up), URI)
    assert code == 0
    assert object_statuses(out)["readme.txt"] == "ok"


def test_verify_fails_when_there_is_no_manifest(capsys, s3):
    code, out, err = run_cli(capsys, s3, "verify", URI)
    assert code == 1
    assert out == ""
    assert "manifest" in err


def test_verify_rejects_arguments_in_the_wrong_order(capsys, s3, backed_up):
    code, _, err = run_cli(capsys, s3, "verify", URI, str(backed_up))
    assert code == 2
    assert "s3://" in err


def test_verify_rejects_more_than_two_paths(capsys, s3, backed_up):
    code, _, _ = run_cli(capsys, s3, "verify", str(backed_up), str(backed_up), URI)
    assert code == 2


def test_verify_lists_problem_lines_in_text_output(capsys, s3, backed_up):
    s3.delete_object(Bucket=BUCKET, Key=f"{PREFIX}/readme.txt")
    code, out, _ = run_cli(capsys, s3, "verify", URI)
    assert code == 1
    assert "missing  readme.txt" in out
    assert "verify failed" in out
