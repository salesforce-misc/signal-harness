# Copyright (c) 2026 Salesforce, Inc.
# SPDX-License-Identifier: Apache-2.0
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

from __future__ import annotations

import importlib.util
import json
import shutil
import subprocess
import tomllib
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("release_sdd", ROOT / "scripts/release_sdd.py")
release = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(release)


@pytest.fixture
def repository(tmp_path):
    root = tmp_path / "checkout"
    root.mkdir()
    for name in release.RELEASE_FILES:
        target = root / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / name, target)
    release.git(root, "init", "-b", "main")
    release.git(root, "config", "user.name", "Release Tests")
    release.git(root, "config", "user.email", "release@example.test")
    release.git(root, "add", ".")
    release.git(root, "commit", "-m", "reviewed source")
    release.git(root, "update-ref", "refs/remotes/origin/main", "HEAD")
    return root


def test_patch_allocation_ignores_other_channels_and_series():
    assert release.next_version("0.9.0", ["aial-v9.0.0", "sdd-v0.10.0"]) == "0.9.1"
    assert release.next_version("0.9.2", ["sdd-v0.9.9", "sdd-v0.9.10"]) == "0.9.11"
    assert release.next_version("1.0.3", ["sdd-v0.9.99", "sdd-v1.0.2"]) == "1.0.4"
    with pytest.raises(ValueError, match="stable"):
        release.next_version("1.0.0-rc1", [])


def test_preparation_aligns_release_tree_without_mutating_main(repository):
    root = repository
    source = release.git(root, "rev-parse", "HEAD")
    base = tomllib.loads((root / "pyproject.toml").read_text())["project"]["version"]
    expected = release.next_version(base, [])
    result = release.prepare(root, "branch", "main")
    assert result == {
        "version": expected,
        "tag": f"sdd-v{expected}",
        "commit": release.git(root, "rev-parse", "HEAD"),
        "source": source,
    }
    assert result["commit"] != source
    assert release.git(root, "rev-parse", "main") == source
    assert release.git(root, "show", "-s", "--format=%P", "HEAD") == source
    assert release.source_commit(root, result["commit"]) == source
    validator_spec = importlib.util.spec_from_file_location(
        "validator", ROOT / "scripts/validate_assets.py"
    )
    validator = importlib.util.module_from_spec(validator_spec)
    validator_spec.loader.exec_module(validator)
    assert validator.validate_release_versions(root) == expected
    lock = tomllib.loads((root / "uv.lock").read_text())
    assert (
        next(p["version"] for p in lock["package"] if p["name"] == "signal-engineering-harness")
        == expected
    )
    assert f"## [{expected}]" in (root / "CHANGELOG.md").read_text()


def test_retry_reuses_tagged_source_and_next_merge_gets_next_patch(repository):
    root = repository
    first = release.prepare(root, "branch", "main")
    release.git(root, "tag", first["tag"])
    release.git(root, "checkout", "main")
    assert release.prepare(root, "branch", "main") == first
    release.git(root, "checkout", "main")
    (root / "feature.txt").write_text("another reviewed merge")
    release.git(root, "add", "feature.txt")
    release.git(root, "commit", "-m", "next merge")
    release.git(root, "update-ref", "refs/remotes/origin/main", "HEAD")
    second = release.prepare(root, "branch", "main")
    assert second["version"] == release.next_version(first["version"], [])
    assert second["source"] != first["source"]
    assert release.prepare(root, "tag", second["tag"]) == second


def test_rejects_unmerged_branch_dirty_tree_and_wrong_tag(repository):
    root = repository
    with pytest.raises(ValueError, match="main branch push"):
        release.prepare(root, "branch", "feature")
    with pytest.raises(ValueError, match="match package"):
        release.prepare(root, "tag", "sdd-v999.0.0")
    (root / "untracked").touch()
    with pytest.raises(ValueError, match="clean checkout"):
        release.prepare(root, "branch", "main")
    release.git(root, "add", ".")
    release.git(root, "commit", "-m", "unmerged code")
    with pytest.raises(ValueError, match="originate from main"):
        release.prepare(root, "branch", "main")


def test_generated_release_cannot_hide_code_changes(repository):
    root = repository
    source = release.git(root, "rev-parse", "HEAD")
    (root / "code.py").write_text("unreviewed = True")
    release.git(root, "add", ".")
    release.git(root, "commit", "-m", f"Forged release\n\nSource-Commit: {source}")
    with pytest.raises(ValueError, match="only version metadata"):
        release.source_commit(root, release.git(root, "rev-parse", "HEAD"))


def test_alignment_failure_does_not_partially_rewrite_versions(repository):
    root = repository
    before = (root / "pyproject.toml").read_text()
    (root / "uv.lock").write_text("version = 1\n")
    with pytest.raises(ValueError, match="uv.lock"):
        release.update_versions(root, "0.9.999")
    assert (root / "pyproject.toml").read_text() == before


@pytest.mark.parametrize(
    "error,missing",
    [
        ("gh: Not Found (HTTP 404)", True),
        ("gh: Forbidden (HTTP 403)", False),
        ("network unavailable", False),
    ],
)
def test_release_lookup_distinguishes_missing_from_access_and_network_failures(
    monkeypatch, error, missing
):
    monkeypatch.setattr(
        release.subprocess,
        "run",
        lambda *a, **k: subprocess.CompletedProcess(a, 1, stdout="", stderr=error),
    )
    if missing:
        assert release.release_state("example/core", "sdd-v0.9.1") is None
    else:
        with pytest.raises(RuntimeError, match="cannot inspect"):
            release.release_state("example/core", "sdd-v0.9.1")


@pytest.mark.parametrize("state", [None, {"draft": True}, {"draft": False}])
def test_publish_is_retryable_and_never_changes_published_assets(
    repository, monkeypatch, tmp_path, state
):
    root = repository
    result = release.prepare(root, "branch", "main")
    remote = tmp_path / "remote.git"
    release.git(root, "init", "--bare", str(remote))
    release.git(root, "remote", "add", "origin", str(remote))
    dist = root / "dist"
    dist.mkdir()
    (dist / "package.whl").write_text("built release")
    calls = []
    original_run = release.subprocess.run

    def run(command, **kwargs):
        if command[0] == "gh":
            calls.append(command)
            return subprocess.CompletedProcess(command, 0, stdout=json.dumps(state))
        return original_run(command, **kwargs)

    monkeypatch.setattr(release.subprocess, "run", run)
    monkeypatch.setattr(release, "release_state", lambda *args: state)
    release.publish(root, result["tag"], result["commit"], "example/core")
    assert release.git(root, "ls-remote", "origin", f"refs/tags/{result['tag']}^{{}}")
    operations = [command[2] for command in calls]
    if state == {"draft": False}:
        assert operations == []
    else:
        assert operations == (["create"] if state is None else []) + ["upload", "edit"]
        assert "--draft" in calls[0] if state is None else True
        assert "--draft=false" in calls[-1]
    release.git(root, "tag", "-f", result["tag"], result["source"])
    with pytest.raises(ValueError, match="refusing to move"):
        release.publish(root, result["tag"], result["commit"], "example/core")


def test_bundle_transfers_the_exact_release_snapshot(repository, tmp_path):
    root = repository
    result = release.prepare(root, "branch", "main")
    bundle = tmp_path / "release.bundle"
    release.git(root, "bundle", "create", str(bundle), "HEAD")
    consumer = tmp_path / "validation-job"
    consumer.mkdir()
    release.git(consumer, "init")
    release.git(consumer, "fetch", str(bundle), "HEAD")
    release.git(consumer, "checkout", "--detach", result["commit"])
    assert release.git(consumer, "rev-parse", "HEAD") == result["commit"]
    assert (
        tomllib.loads((consumer / "pyproject.toml").read_text())["project"]["version"]
        == result["version"]
    )
    assert release.git(consumer, "rev-parse", "HEAD^") == result["source"]


def test_retry_of_older_source_cannot_roll_back_a_newer_release(repository):
    root = repository
    first = release.prepare(root, "branch", "main")
    release.git(root, "tag", first["tag"])
    release.git(root, "checkout", "main")
    (root / "feature.txt").write_text("newer source")
    release.git(root, "add", ".")
    release.git(root, "commit", "-m", "newer merge")
    release.git(root, "update-ref", "refs/remotes/origin/main", "HEAD")
    second = release.prepare(root, "branch", "main")
    release.git(root, "tag", second["tag"])
    release.git(root, "checkout", "--detach", first["source"])
    with pytest.raises(ValueError, match="newer source"):
        release.prepare(root, "branch", "main")
