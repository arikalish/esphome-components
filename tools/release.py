"""Create one patch release per merged PR, safely resuming workflow reruns."""

import argparse
import json
import logging
import os
from pathlib import Path
import re
import subprocess


LOGGER = logging.getLogger(__name__)
VERSION_PATTERN = r"(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)"


def git(root, *args):
    result = subprocess.run(
        ["git", *args], cwd=root, capture_output=True, text=True, encoding="utf-8"
    )
    if result.returncode:
        LOGGER.error("%s", result.stderr.strip())
    result.check_returncode()
    return result.stdout.strip()


def version(text):
    value = text.strip()
    if not re.fullmatch(VERSION_PATTERN, value):
        raise ValueError("VERSION must contain a three-part release version")
    return value


def validate_commit(commit):
    if not re.fullmatch(r"[0-9a-fA-F]{40}", commit):
        raise ValueError("A merge commit SHA is required")


def enabled(root, title, merge_commit):
    validate_commit(merge_commit)
    subject = git(root, "show", "-s", "--format=%s", merge_commit, "--")
    return all("[skip release]" not in text.lower() for text in (title, subject))


def prepare(root, pr, merge_commit):
    if pr < 1:
        raise ValueError("A positive PR number is required")
    validate_commit(merge_commit)
    if git(root, "status", "--porcelain"):
        raise RuntimeError("Release preparation requires a clean checkout")
    git(root, "config", "user.name", "github-actions[bot]")
    git(root, "config", "user.email", "41898282+github-actions[bot]@users.noreply.github.com")
    marker = f"ESPHome-Components-Release-PR: {pr}"

    for attempt in range(5):
        git(root, "fetch", "--no-prune", "--tags", "origin",
            "+refs/heads/main:refs/remotes/origin/main")
        base = git(root, "rev-parse", "refs/remotes/origin/main")
        git(root, "merge-base", "--is-ancestor", merge_commit, base)
        previous = git(
            root, "log", "--first-parent", "--format=%H",
            f"--grep=^{marker}$", f"{merge_commit}..{base}", "--",
        ).splitlines()
        if len(previous) > 1:
            raise RuntimeError(f"Multiple release commits claim PR {pr}")
        if previous:
            commit = previous[0]
            tag = "v" + version(git(root, "show", f"{commit}:VERSION"))
            if git(root, "rev-parse", f"refs/tags/{tag}^{{commit}}") != commit:
                raise RuntimeError(f"Existing release tag {tag} points to a different commit")
            git(root, "switch", "--detach", commit)
            return tag

        major, minor, patch = version(git(root, "show", f"{base}:VERSION")).split(".")
        next_version = f"{major}.{minor}.{int(patch) + 1}"
        tag = "v" + next_version
        if git(root, "tag", "--list", tag):
            raise RuntimeError(f"Tag {tag} already exists; refusing to overwrite it")
        git(root, "switch", "--detach", base)
        (root / "VERSION").write_text(next_version + "\n", encoding="utf-8", newline="\n")
        git(root, "add", "--", "VERSION")
        git(root, "commit", "-m", f"Release {tag}", "-m",
            marker + "\n\nCo-authored-by: Copilot "
            "<223556219+Copilot@users.noreply.github.com>")
        git(root, "tag", tag)
        try:
            git(root, "push", "--atomic", "origin", "HEAD:refs/heads/main",
                f"refs/tags/{tag}:refs/tags/{tag}")
        except subprocess.CalledProcessError:
            git(root, "tag", "--delete", tag)
            git(root, "fetch", "--no-prune", "origin",
                "+refs/heads/main:refs/remotes/origin/main")
            if git(root, "rev-parse", "refs/remotes/origin/main") == base:
                raise
            LOGGER.warning("main advanced during release preparation; retry %s", attempt + 1)
        else:
            return tag
    raise RuntimeError("main kept advancing; rerun the release workflow")


def gh(*args):
    result = subprocess.run(["gh", *args], capture_output=True, text=True, encoding="utf-8")
    if result.returncode:
        LOGGER.error("%s", result.stderr.strip())
    result.check_returncode()
    return result.stdout


def publish(tag, repository):
    if not re.fullmatch("v" + VERSION_PATTERN, tag):
        raise ValueError("A three-part version tag is required")
    if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repository):
        raise ValueError("GH_REPO must be owner/repository")
    repo = "github.com/" + repository
    records = gh("api", "--hostname", "github.com", f"repos/{repository}/releases",
                 "--paginate", "--jq", ".[] | {tag_name,draft,prerelease} | @json")
    releases = [json.loads(line) for line in records.splitlines()]
    existing = [record for record in releases if record["tag_name"] == tag]
    if len(existing) > 1:
        raise RuntimeError(f"Multiple releases match {tag}")
    if not existing:
        gh("release", "create", tag, "--repo", repo, "--verify-tag",
           "--generate-notes", "--title", f"ESPHome Components {tag}")
    elif existing[0]["prerelease"]:
        raise RuntimeError(f"Existing release {tag} is a prerelease")
    elif existing[0]["draft"]:
        gh("release", "edit", tag, "--repo", repo, "--draft=false")
    result = json.loads(gh("release", "view", tag, "--repo", repo,
                           "--json", "tagName,isDraft,isPrerelease"))
    if result["tagName"] != tag or result["isDraft"] or result["isPrerelease"]:
        raise RuntimeError(f"Release {tag} was not published successfully")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    check = commands.add_parser("check")
    check.add_argument("--title", required=True)
    check.add_argument("--merge-commit", required=True)
    check.add_argument("--output", type=Path, required=True)
    bump = commands.add_parser("prepare")
    bump.add_argument("--pr", type=int, required=True)
    bump.add_argument("--merge-commit", required=True)
    bump.add_argument("--output", type=Path, required=True)
    release = commands.add_parser("publish")
    release.add_argument("--tag", required=True)
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    root = Path.cwd()
    if args.command == "check":
        value = str(enabled(root, args.title, args.merge_commit)).lower()
        with args.output.open("a", encoding="utf-8") as output:
            output.write(f"enabled={value}\n")
    elif args.command == "prepare":
        tag = prepare(root, args.pr, args.merge_commit)
        with args.output.open("a", encoding="utf-8") as output:
            output.write(f"tag={tag}\n")
    else:
        publish(args.tag, os.environ["GH_REPO"])


if __name__ == "__main__":
    main()
