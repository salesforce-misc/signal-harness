#!/usr/bin/env python3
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

import argparse
import json
import os
import re
import subprocess
import tomllib
from pathlib import Path

VERSION_FILES = {
    "pyproject.toml": r'(?m)^version = "{old}"$',
    "src/signal_harness/__init__.py": r'(?m)^__version__ = "{old}"$',
    "plugins/signal-harness/skills/signal-harness/SKILL.md": r"(?m)^  version: {old}$",
    "plugins/signal-harness/.claude-plugin/plugin.json": r'"version": "{old}"',
    "plugins/signal-harness/.codex-plugin/plugin.json": r'"version": "{old}"',
}
RELEASE_FILES = {*VERSION_FILES, "uv.lock", "CHANGELOG.md"}


def git(root: Path, *args: str) -> str:
    return subprocess.check_output(["git", "-C", str(root), *args], text=True).strip()


def version_tuple(version: str) -> tuple[int, int, int]:
    if not re.fullmatch(r"(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)", version):
        raise ValueError(f"expected a stable major.minor.patch version, got {version!r}")
    major, minor, patch = map(int, version.split("."))
    return major, minor, patch


def next_version(base: str, tags: list[str]) -> str:
    major, minor, patch = version_tuple(base)
    for tag in tags:
        if re.fullmatch(r"sdd-v[0-9]+\.[0-9]+\.[0-9]+", tag):
            candidate = version_tuple(tag.removeprefix("sdd-v"))
            if candidate[:2] == (major, minor):
                patch = max(patch, candidate[2])
    return f"{major}.{minor}.{patch + 1}"


def update_versions(root: Path, version: str) -> None:
    version_tuple(version)
    old = tomllib.loads((root / "pyproject.toml").read_text())["project"]["version"]
    updates = {}
    for name, pattern in VERSION_FILES.items():
        content = (root / name).read_text()
        updated, count = re.subn(
            pattern.format(old=re.escape(old)),
            lambda match: match[0].replace(old, version),
            content,
        )
        if count != 1:
            raise ValueError(f"expected exactly one aligned version in {name}")
        updates[name] = updated
    lock = (root / "uv.lock").read_text()
    pattern = (
        r'(\[\[package\]\]\nname = "signal-engineering-harness"\nversion = ")'
        + re.escape(old)
        + '"'
    )
    updated, count = re.subn(pattern, lambda match: match[1] + version + '"', lock)
    if count != 1:
        raise ValueError("expected exactly one aligned core package version in uv.lock")
    updates["uv.lock"] = updated
    for name, content in updates.items():
        (root / name).write_text(content)


def source_commit(root: Path, commit: str) -> str:
    """Accept main commits or our version-only children of main commits."""
    if (
        subprocess.run(
            ["git", "-C", str(root), "merge-base", "--is-ancestor", commit, "origin/main"],
            check=False,
        ).returncode
        == 0
    ):
        return commit
    message = git(root, "show", "-s", "--format=%B", commit)
    match = re.search(r"(?m)^Source-Commit: ([0-9a-f]{40})$", message)
    if not match:
        raise ValueError("release must originate from main")
    source = match[1]
    if git(root, "rev-list", "--parents", "-n", "1", commit).split() != [commit, source]:
        raise ValueError("release commit must have its source as its only parent")
    git(root, "merge-base", "--is-ancestor", source, "origin/main")
    changed = set(git(root, "diff", "--name-only", source, commit).splitlines())
    if not changed or not changed.issubset(RELEASE_FILES):
        raise ValueError("release commit may change only version metadata and changelog")
    return source


def prepare(root: Path, ref_type: str, ref_name: str) -> dict[str, str]:
    if git(root, "status", "--porcelain"):
        raise ValueError("release preparation requires a clean checkout")
    head = git(root, "rev-parse", "HEAD")
    source = source_commit(root, head)
    base = tomllib.loads((root / "pyproject.toml").read_text())["project"]["version"]
    version_tuple(base)
    if ref_type == "tag":
        if ref_name != f"sdd-v{base}":
            raise ValueError("release tag must match package version")
        return {"version": base, "tag": ref_name, "commit": head, "source": source}
    if ref_type != "branch" or ref_name != "main" or head != source:
        raise ValueError("automatic releases require a main branch push")
    tags = git(root, "tag", "--list", "sdd-v*").splitlines()
    # Never publish an older source after a newer merge has already been tagged.
    candidates = []
    for tag in tags:
        if not re.fullmatch(r"sdd-v[0-9]+\.[0-9]+\.[0-9]+", tag):
            continue
        commit = git(root, "rev-parse", f"refs/tags/{tag}^{{commit}}")
        tagged_source = source_commit(root, commit)
        if (
            tagged_source != source
            and subprocess.run(
                ["git", "-C", str(root), "merge-base", "--is-ancestor", source, tagged_source],
                check=False,
            ).returncode
            == 0
        ):
            raise ValueError("a newer source is already released; rerun its workflow instead")
        candidates.append((tag, commit, tagged_source))
    # An existing tag reserves this source's version even if publication failed.
    for tag, commit, tagged_source in candidates:
        if tagged_source == source:
            git(root, "checkout", "--detach", commit)
            actual = tomllib.loads((root / "pyproject.toml").read_text())["project"]["version"]
            if tag != f"sdd-v{actual}":
                raise ValueError("existing release tag does not match its package version")
            return {"version": actual, "tag": tag, "commit": commit, "source": source}
    version = next_version(base, tags)
    git(root, "checkout", "--detach", head)
    update_versions(root, version)
    changelog = root / "CHANGELOG.md"
    text = changelog.read_text()
    marker = "## [Unreleased]"
    if text.count(marker) != 1:
        raise ValueError("changelog must contain one Unreleased heading")
    changelog.write_text(
        text.replace(marker, marker + f"\n\n## [{version}]\n\nSource-Commit: `{source}`", 1)
    )
    git(root, "add", "--", *sorted(RELEASE_FILES))
    git(
        root,
        "-c",
        "user.name=github-actions[bot]",
        "-c",
        "user.email=41898282+github-actions[bot]@users.noreply.github.com",
        "commit",
        "-m",
        f"Release SDD {version}\n\nSource-Commit: {source}",
    )
    return {
        "version": version,
        "tag": f"sdd-v{version}",
        "commit": git(root, "rev-parse", "HEAD"),
        "source": source,
    }


def release_state(repository: str, tag: str) -> dict | None:
    result = subprocess.run(
        ["gh", "api", f"repos/{repository}/releases/tags/{tag}"],
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode:
        if "(HTTP 404)" in result.stderr:
            return None
        raise RuntimeError(f"cannot inspect existing release: {result.stderr}")
    return json.loads(result.stdout)


def publish(root: Path, tag: str, commit: str, repository: str) -> None:
    version = tomllib.loads((root / "pyproject.toml").read_text())["project"]["version"]
    if tag != f"sdd-v{version}" or git(root, "rev-parse", "HEAD") != commit:
        raise ValueError("publication must use the validated release commit and version")
    existing = git(root, "tag", "--list", tag)
    if existing:
        if git(root, "rev-parse", f"refs/tags/{tag}^{{commit}}") != commit:
            raise ValueError("refusing to move an existing release tag")
    else:
        git(
            root,
            "-c",
            "user.name=github-actions[bot]",
            "-c",
            "user.email=41898282+github-actions[bot]@users.noreply.github.com",
            "tag",
            "-a",
            tag,
            commit,
            "-m",
            f"Signal Harness SDD {version}",
        )
    git(root, "push", "origin", f"refs/tags/{tag}")
    state = release_state(repository, tag)
    if state is not None and not state["draft"]:
        print(f"{tag} is already published; preserving its assets")
        return
    command = ["gh", "release"]
    if state is None:
        subprocess.run(
            command
            + [
                "create",
                tag,
                "--repo",
                repository,
                "--verify-tag",
                "--draft",
                "--generate-notes",
                "--title",
                f"Signal Harness SDD {version}",
            ],
            check=True,
        )
    artifacts = sorted(str(path) for path in (root / "dist").iterdir() if path.is_file())
    if not artifacts:
        raise ValueError("release artifacts are missing")
    subprocess.run(
        command + ["upload", tag, *artifacts, "--repo", repository, "--clobber"], check=True
    )
    subprocess.run(
        command + ["edit", tag, "--repo", repository, "--draft=false", "--latest"], check=True
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="Prepare and publish immutable SDD patch releases")
    parser.add_argument("command", choices=("prepare", "publish"))
    parser.add_argument("--root", type=Path, default=Path.cwd())
    parser.add_argument("--ref-type")
    parser.add_argument("--ref-name")
    parser.add_argument("--tag")
    parser.add_argument("--commit")
    args = parser.parse_args()
    if args.command == "prepare":
        result = prepare(
            args.root,
            args.ref_type or os.environ["GITHUB_REF_TYPE"],
            args.ref_name or os.environ["GITHUB_REF_NAME"],
        )
        with Path(os.environ["GITHUB_OUTPUT"]).open("a") as output:
            for name, value in result.items():
                output.write(f"{name}={value}\n")
    else:
        publish(args.root, args.tag, args.commit, os.environ["GITHUB_REPOSITORY"])


if __name__ == "__main__":
    main()
