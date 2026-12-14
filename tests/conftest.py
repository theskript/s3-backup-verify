from __future__ import annotations

import socket

import boto3
import pytest
from moto import mock_aws

from helpers import (
    BUCKET,
    SAMPLE_FILES,
    SECRET,
    URI,
    FaultyClient,
    SleepRecorder,
    run_cli,
    write_tree,
)


@pytest.fixture(autouse=True)
def aws_environment(monkeypatch, tmp_path):
    for name in ("AWS_PROFILE", "AWS_ENDPOINT_URL", "AWS_SESSION_TOKEN"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "testing")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", SECRET)
    monkeypatch.setenv("AWS_DEFAULT_REGION", "us-east-1")
    monkeypatch.setenv("AWS_EC2_METADATA_DISABLED", "true")
    monkeypatch.setenv("AWS_CONFIG_FILE", str(tmp_path / "no-config"))
    monkeypatch.setenv("AWS_SHARED_CREDENTIALS_FILE", str(tmp_path / "no-credentials"))


@pytest.fixture(autouse=True)
def block_network(monkeypatch):
    def refuse(self, *args, **kwargs):
        raise RuntimeError("network access is not allowed in tests")

    monkeypatch.setattr(socket.socket, "connect", refuse)
    monkeypatch.setattr(socket.socket, "connect_ex", refuse)


@pytest.fixture(autouse=True)
def block_real_sleep(monkeypatch):
    def refuse(seconds):
        raise AssertionError("tests must inject a sleep function")

    monkeypatch.setattr("time.sleep", refuse)


@pytest.fixture
def s3():
    with mock_aws():
        client = boto3.client("s3", region_name="us-east-1")
        client.create_bucket(Bucket=BUCKET)
        yield client


@pytest.fixture
def faulty(s3):
    return FaultyClient(s3)


@pytest.fixture
def sleeps():
    return SleepRecorder()


@pytest.fixture
def source(tmp_path):
    root = tmp_path / "source"
    write_tree(root, SAMPLE_FILES)
    return root


@pytest.fixture
def backed_up(capsys, s3, source):
    code, _, err = run_cli(capsys, s3, "backup", str(source), URI)
    assert code == 0, err
    return source
