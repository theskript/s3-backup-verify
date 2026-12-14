from __future__ import annotations

import json

import pytest

from helpers import FIXED_NOW, SAMPLE_FILES, sha, write_tree
from s3_backup_verify.errors import ProblemFound, UsageError
from s3_backup_verify.manifest import (
    FileEntry,
    build_manifest,
    parse_manifest,
    scan_directory,
    serialise,
)


def make_document(key="a.txt", size=1, digest=None, version=1):
    return json.dumps(
        {
            "version": version,
            "created": "2026-01-15T09:30:00Z",
            "files": {key: {"size": size, "sha256": digest or sha(b"x")}},
        }
    ).encode()


def test_scan_returns_relative_posix_keys_in_sorted_order(tmp_path):
    root = tmp_path / "source"
    names = ["b.txt", "a/z.txt", "a/b/c.txt", "A.txt"]
    write_tree(root, {name: b"x" for name in names})
    assert list(scan_directory(root)) == sorted(names)


def test_scan_records_size_and_sha256_for_each_file(source):
    files = scan_directory(source)
    for key, data in SAMPLE_FILES.items():
        assert files[key] == FileEntry(len(data), sha(data))


def test_scan_refuses_a_missing_directory(tmp_path):
    with pytest.raises(UsageError):
        scan_directory(tmp_path / "nowhere")


def test_scan_refuses_an_empty_directory(tmp_path):
    (tmp_path / "empty").mkdir()
    with pytest.raises(UsageError):
        scan_directory(tmp_path / "empty")


def test_scan_ignores_a_directory_that_holds_only_empty_folders(tmp_path):
    (tmp_path / "hollow" / "inner").mkdir(parents=True)
    with pytest.raises(UsageError):
        scan_directory(tmp_path / "hollow")


def test_scan_ignores_symlinks_that_escape_the_source(source, tmp_path):
    outside = tmp_path / "outside.txt"
    outside.write_bytes(b"secret")
    (source / "escape.txt").symlink_to(outside)
    (source / "escape-dir").symlink_to(tmp_path, target_is_directory=True)
    assert "escape.txt" not in scan_directory(source)
    assert not any(key.startswith("escape-dir") for key in scan_directory(source))


def test_scan_follows_a_symlink_to_a_file_inside_the_source(source):
    (source / "alias.txt").symlink_to(source / "readme.txt")
    files = scan_directory(source)
    assert files["alias.txt"] == files["readme.txt"]


def test_scan_refuses_a_top_level_file_named_like_the_manifest(source):
    (source / "manifest.json").write_bytes(b"{}")
    with pytest.raises(UsageError):
        scan_directory(source)


def test_manifest_json_has_the_documented_shape(source):
    manifest = build_manifest(scan_directory(source), FIXED_NOW)
    document = json.loads(serialise(manifest))
    assert list(document) == ["version", "created", "files"]
    assert document["version"] == 1
    assert document["files"]["readme.txt"] == {
        "size": len(SAMPLE_FILES["readme.txt"]),
        "sha256": sha(SAMPLE_FILES["readme.txt"]),
    }


def test_manifest_created_is_a_utc_iso8601_timestamp(source):
    manifest = build_manifest(scan_directory(source), FIXED_NOW)
    assert manifest.created == "2026-01-15T09:30:00Z"


def test_manifest_lists_files_in_sorted_order(source):
    document = json.loads(serialise(build_manifest(scan_directory(source), FIXED_NOW)))
    assert list(document["files"]) == sorted(SAMPLE_FILES)


def test_manifest_round_trips_through_parse(source):
    manifest = build_manifest(scan_directory(source), FIXED_NOW)
    assert parse_manifest(serialise(manifest)) == manifest


def test_parse_rejects_invalid_json():
    with pytest.raises(ProblemFound):
        parse_manifest(b"not json")


def test_parse_rejects_an_unknown_version():
    with pytest.raises(ProblemFound):
        parse_manifest(make_document(version=2))


def test_parse_rejects_a_checksum_that_is_not_sha256_hex():
    with pytest.raises(ProblemFound):
        parse_manifest(make_document(digest="abc123"))


def test_parse_rejects_a_negative_size():
    with pytest.raises(ProblemFound):
        parse_manifest(make_document(size=-1))


@pytest.mark.parametrize(
    "key",
    ["../escape.txt", "/absolute.txt", "a//b.txt", "a/../b.txt", "manifest.json", "back\\slash.txt", ""],
)
def test_parse_rejects_unsafe_paths(key):
    with pytest.raises(ProblemFound):
        parse_manifest(make_document(key=key))
