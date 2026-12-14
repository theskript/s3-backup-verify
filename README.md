# s3-backup-verify

A command line tool that backs a directory up to an S3 prefix and then verifies every object. It writes a manifest with a sha256 per file, uploads only what is new or changed, never deletes anything from the bucket, and reports problems through distinct exit codes. All sample data in this repository is invented.

## The problem

A backup that is never checked is a hope, not a backup. Objects go missing, get overwritten or are written with the wrong content, and a plain sync command reports success regardless. This tool keeps a record of what should be in the bucket and compares the bucket with that record on demand.

## What it does

- Walks the source directory in sorted order and records each file under a relative POSIX path with its size and sha256.
- Compares the result with the manifest already stored under the prefix and uploads only new or changed files. The sha256 is also stored as object metadata.
- Uploads the new manifest last, so an interrupted run never leaves a manifest that lists files which were not uploaded.
- Never deletes remote objects. A file removed locally is reported as `removed_locally`, stays in the bucket and stays in the manifest, so it can still be restored.
- Ignores symlinks that point outside the source. Symlinks to files inside the source are followed; symlinked directories are skipped.
- Refuses a missing or empty source, and refuses a prefix that is empty, has an empty, `.` or `..` segment, or does not end with a non-empty path segment (`s3://bucket/` is rejected, `s3://bucket/backups/site` and `s3://bucket/backups/site/` are accepted).
- Verifies each object as `ok`, `missing`, `extra`, `size_mismatch` or `checksum_mismatch`.
- Restores from the manifest, checks the sha256 after each download, and refuses to overwrite existing files unless `--force` is given.
- Retries throttling and 5xx errors with fixed delays of 0.5, 1 and 2 seconds (four attempts in total). Other errors, such as `AccessDenied` and `NoSuchBucket`, fail at once. Error messages name the AWS error code and never print credentials.

## Commands

Install with `pip install .` (Python 3.12 or later). Credentials and region come from the usual boto3 sources.

### backup

```
s3-backup-verify backup SRC s3://bucket/prefix [--json]
```

```
$ s3-backup-verify backup ./data s3://example-bucket/nightly/site
uploaded docs/guide.md
backup complete: 1 uploaded, 41 unchanged, 0 removed locally
```

The JSON report has the keys `command`, `ok`, `uploaded`, `unchanged`, `removed_locally`, `bytes_uploaded` and `manifest_written`. The manifest is only rewritten when something was uploaded.

### verify

```
s3-backup-verify verify [SRC] s3://bucket/prefix [--json]
```

Without `SRC`, every object under the prefix is checked against the manifest: its presence, its size and the sha256 stored in its metadata. With `SRC`, each file in the manifest that still exists locally is also hashed and compared with the manifest. Files removed locally are not reported.

```
$ s3-backup-verify verify ./data s3://example-bucket/nightly/site
missing  docs/guide.md
verify failed: 41 ok, 1 missing, 0 extra, 0 size_mismatch, 0 checksum_mismatch
```

Statuses:

| Status | Meaning |
| --- | --- |
| `ok` | Present, same size and checksum as the manifest (and as the local file, when `SRC` is given). |
| `missing` | In the manifest, not in the bucket. |
| `extra` | In the bucket under the prefix, not in the manifest (`manifest.json` itself is excluded). |
| `size_mismatch` | The object size differs from the manifest. |
| `checksum_mismatch` | The sha256 in the object metadata differs from the manifest or is absent, or the local file differs from the manifest. |

Verification reads object metadata, not object bodies. A body altered without changing its size or metadata is found by `restore`, which hashes what it downloads.

### restore

```
s3-backup-verify restore s3://bucket/prefix DEST [--dry-run] [--force] [--json]
```

```
$ s3-backup-verify restore s3://example-bucket/nightly/site ./restored --dry-run
would_restore  docs/guide.md
would_restore  readme.txt
dry run: ok; nothing was written
```

Each file is downloaded to a temporary `.part` file, hashed, and moved into place only if the sha256 matches the manifest. If any destination file already exists and `--force` is not given, nothing is written and the command exits with 1. `--dry-run` lists what would be written and touches nothing.

## Exit codes

| Code | Meaning |
| --- | --- |
| 0 | Success. |
| 1 | Verification or restore found a problem, or the manifest is missing or invalid. |
| 2 | Usage or configuration error: bad arguments, invalid prefix, missing or empty source, unwritable destination. |
| 3 | AWS error after retries, or an error that is not retried. |

## Manifest format

`manifest.json` is stored directly under the prefix.

```json
{
  "version": 1,
  "created": "2026-01-15T09:30:00Z",
  "files": {
    "docs/guide.md": { "size": 8, "sha256": "<64 hex characters>" },
    "readme.txt": { "size": 6, "sha256": "<64 hex characters>" }
  }
}
```

Paths are relative, use `/` and are listed in sorted order. A manifest that contains an absolute path, a `..` segment or an unknown version is rejected.

## Scheduling

`examples/backup-workflow.yml` is a GitHub Actions workflow that runs on a cron schedule and on manual dispatch. It requests the `id-token: write` permission, assumes an AWS role through OIDC with `aws-actions/configure-aws-credentials` (the role ARN (`AWS_BACKUP_ROLE_ARN`), bucket name (`BACKUP_BUCKET`) and region (`AWS_REGION`) come from repository variables, so no long-lived access keys are stored), then runs `backup` followed by `verify`. A failed verification fails the job through the exit code.

The file is an example and is deliberately not under `.github/workflows`. It assumes the tool and the directory to back up are in the same repository; change the install step otherwise. The role needs permission to list the bucket and to read and write objects under the prefix. Withholding delete permission adds a second layer to the tool's own append-only behaviour.

## Tests

Run them with `pip install -e '.[dev]'` and `pytest`. Files are grouped by topic:

- `test_manifest.py`: directory scanning, ordering, symlink handling, manifest serialisation, parsing and validation.
- `test_backup.py`: first and repeated runs, skip-unchanged, changed and removed files, append-only behaviour, prefix validation, empty and missing sources.
- `test_verify.py`: each verification status, comparison with a local source, JSON output, argument handling.
- `test_restore.py`: full restore, dry run, overwrite refusal, `--force`, corruption detection, unsafe manifest paths.
- `test_retry.py`: backoff delays, retryable and non-retryable errors, retries through the store and the command line.
- `test_cli.py`: every exit code through `main(argv)`, output formats, the console script run in a subprocess, and checks that network access is blocked and that dummy credentials and a fixed region are in place.

Time and sleeping are injected, so no test waits. A fixture sets dummy AWS environment variables and `AWS_DEFAULT_REGION=us-east-1`.

## What the tests do not show

All tests run against moto. No real AWS account was used. IAM policy and OIDC trust were not exercised. S3 behaviours that moto does not model, such as eventual error modes and throttling, were simulated with a stub that raises `ClientError` for chosen calls.

## Licence

MIT. See `LICENSE`.
