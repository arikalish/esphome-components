"""Release regressions using isolated local Git repositories, never GitHub."""

import importlib.util
import json
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock


ROOT = Path(__file__).resolve().parent.parent
SPEC = importlib.util.spec_from_file_location("component_release", ROOT / "tools" / "release.py")
release = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(release)


class ReleaseTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.remote = self.folder / "remote.git"
        self.seed = self.folder / "seed"
        self.repo = self.folder / "checkout"
        self.run_git(self.folder, "init", "--bare", str(self.remote))
        self.run_git(self.folder, "init", "--initial-branch=main", str(self.seed))
        self.run_git(self.seed, "config", "user.name", "Release Test")
        self.run_git(self.seed, "config", "user.email", "test@example.invalid")
        (self.seed / "VERSION").write_text("1.2.9\n")
        (self.seed / "tools").mkdir()
        (self.seed / "tools" / "version-info.sh").write_text(
            (ROOT / "tools" / "version-info.sh").read_text(), newline="\n"
        )
        self.run_git(self.seed, "add", ".")
        self.run_git(self.seed, "commit", "-m", "Merged test PR")
        self.merge = self.run_git(self.seed, "rev-parse", "HEAD")
        self.run_git(self.seed, "remote", "add", "origin", str(self.remote))
        self.run_git(self.seed, "push", "origin", "main")
        self.run_git(self.folder, "clone", "--branch", "main", str(self.remote), str(self.repo))

    def run_git(self, root, *args):
        return subprocess.run(
            ["git", *args], cwd=root, check=True, capture_output=True, text=True
        ).stdout.strip()

    def advance_main(self, subject="Another merged PR"):
        self.run_git(self.seed, "fetch", "--no-prune", "origin",
                     "+refs/heads/main:refs/remotes/origin/main")
        self.run_git(self.seed, "merge", "--ff-only", "origin/main")
        (self.seed / "change.txt").write_text(subject)
        self.run_git(self.seed, "add", "change.txt")
        self.run_git(self.seed, "commit", "-m", subject)
        self.run_git(self.seed, "push", "origin", "main")
        return self.run_git(self.seed, "rev-parse", "HEAD")

    def test_patch_bump_atomic_tag_and_rerun(self):
        self.assertEqual(release.prepare(self.repo, 17, self.merge), "v1.2.10")
        head = self.run_git(self.remote, "rev-parse", "main")
        self.assertEqual(self.run_git(self.remote, "rev-parse", "v1.2.10"), head)
        self.assertEqual(self.run_git(self.remote, "show", "main:VERSION"), "1.2.10")
        self.assertEqual(release.prepare(self.repo, 17, self.merge), "v1.2.10")
        self.assertEqual(self.run_git(self.remote, "rev-parse", "main"), head)
        second = self.advance_main()
        self.assertEqual(release.prepare(self.repo, 18, second), "v1.2.11")
        self.assertEqual(release.prepare(self.repo, 17, self.merge), "v1.2.10")
        if shutil.which("bash"):
            reported = subprocess.run(
                ["bash", "tools/version-info.sh"], cwd=self.repo,
                check=True, capture_output=True, text=True,
            ).stdout.strip()
            self.assertRegex(reported, r"^1\.2\.10-[0-9a-f]+$")

    def test_skip_markers_in_title_and_exact_merge_subject(self):
        self.assertTrue(release.enabled(self.repo, "Fix UPS readings", self.merge))
        self.assertFalse(release.enabled(self.repo, "[SKIP RELEASE] Docs", self.merge))
        commit = self.advance_main("[skip release] Maintenance")
        self.run_git(self.repo, "fetch", "origin", "main")
        self.assertFalse(release.enabled(self.repo, "Maintenance", commit))
        self.assertTrue(release.enabled(self.repo, "Fix UPS readings", self.merge))

    def test_workflow_accepts_dash_prefixed_titles(self):
        workflow = (ROOT / ".github" / "workflows" / "release.yml").read_text()
        command = next(
            line.strip().removeprefix("run: ")
            for line in workflow.splitlines()
            if "run: python tools/release.py check " in line
        )
        output = self.folder / "outputs"
        for title, expected in (("--help", "true"), ("--docs [skip release]", "false")):
            with self.subTest(title=title):
                output.unlink(missing_ok=True)
                values = {"$PR_TITLE": title, "$MERGE_COMMIT": self.merge,
                          "$GITHUB_OUTPUT": str(output)}
                args = shlex.split(command)
                args[0] = sys.executable
                args[1] = str(ROOT / "tools" / "release.py")
                for index, arg in enumerate(args):
                    for variable, value in values.items():
                        arg = arg.replace(variable, value)
                    args[index] = arg
                result = subprocess.run(
                    args, cwd=self.repo, capture_output=True, text=True
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(output.read_text().strip(), f"enabled={expected}")

    def test_marker_in_triggering_pr_does_not_claim_a_release(self):
        merge = self.advance_main(
            "Merged PR with a marker\n\nESPHome-Components-Release-PR: 17"
        )
        self.assertEqual(release.prepare(self.repo, 17, merge), "v1.2.10")
        self.assertEqual(release.prepare(self.repo, 17, merge), "v1.2.10")

    def test_marker_in_later_pr_side_branch_does_not_claim_a_release(self):
        self.run_git(self.seed, "switch", "-c", "feature")
        (self.seed / "feature.txt").write_text("A later PR's change")
        self.run_git(self.seed, "add", "feature.txt")
        self.run_git(self.seed, "commit", "-m", "PR-authored commit",
                     "-m", "ESPHome-Components-Release-PR: 17")
        self.run_git(self.seed, "switch", "main")
        self.run_git(self.seed, "merge", "--no-ff", "feature", "-m", "Merge later PR")
        self.run_git(self.seed, "push", "origin", "main")
        self.assertEqual(release.prepare(self.repo, 17, self.merge), "v1.2.10")
        self.assertEqual(
            self.run_git(self.remote, "show", "main:feature.txt"), "A later PR's change"
        )

    def test_existing_tag_is_not_overwritten(self):
        self.run_git(self.repo, "tag", "v1.2.10")
        with self.assertRaisesRegex(RuntimeError, "already exists"):
            release.prepare(self.repo, 17, self.merge)
        self.assertEqual(self.run_git(self.remote, "rev-parse", "main"), self.merge)
        self.assertEqual((self.repo / "VERSION").read_text().strip(), "1.2.9")

    def test_malformed_version_and_dirty_checkout_fail_explicitly(self):
        (self.seed / "VERSION").write_text("01.2.3\n")
        self.run_git(self.seed, "add", "VERSION")
        self.run_git(self.seed, "commit", "-m", "Invalid version")
        self.run_git(self.seed, "push", "origin", "main")
        with self.assertRaisesRegex(ValueError, "three-part"):
            release.prepare(self.repo, 17, self.merge)
        (self.repo / "untracked.txt").write_text("Preserve this work")
        with self.assertRaisesRegex(RuntimeError, "clean checkout"):
            release.prepare(self.repo, 17, self.merge)
        self.assertTrue((self.repo / "untracked.txt").exists())

    def test_inconsistent_resume_tag_fails(self):
        (self.seed / "VERSION").write_text("1.2.10\n")
        self.run_git(self.seed, "add", "VERSION")
        self.run_git(self.seed, "commit", "-m", "Release v1.2.10",
                     "-m", "ESPHome-Components-Release-PR: 17")
        self.run_git(self.seed, "tag", "v1.2.10", self.merge)
        self.run_git(self.seed, "push", "origin", "main", "v1.2.10")
        with self.assertRaisesRegex(RuntimeError, "different commit"):
            release.prepare(self.repo, 17, self.merge)

    def test_main_advance_retries_without_losing_changes(self):
        actual_git = release.git
        pushes = 0

        def racing_git(root, *args):
            nonlocal pushes
            if args[0] == "push":
                pushes += 1
                if pushes == 1:
                    self.advance_main("Concurrent merge")
            return actual_git(root, *args)

        with mock.patch.object(release, "git", side_effect=racing_git):
            self.assertEqual(release.prepare(self.repo, 17, self.merge), "v1.2.10")
        self.assertEqual(pushes, 2)
        self.assertEqual(self.run_git(self.remote, "show", "main:change.txt"), "Concurrent merge")

    def test_rejected_atomic_push_leaves_remote_version_and_tags_unchanged(self):
        hook = self.remote / "hooks" / "pre-receive"
        hook.write_text("#!/bin/sh\nexit 1\n")
        hook.chmod(0o755)
        with self.assertRaises(subprocess.CalledProcessError):
            release.prepare(self.repo, 17, self.merge)
        self.assertEqual(self.run_git(self.remote, "rev-parse", "main"), self.merge)
        self.assertEqual(self.run_git(self.remote, "tag", "--list", "v1.2.10"), "")
        self.assertEqual(self.run_git(self.repo, "tag", "--list", "v1.2.10"), "")

    def test_publish_create_resume_draft_and_existing_release(self):
        published = json.dumps({"tagName": "v1.2.10", "isDraft": False, "isPrerelease": False})
        for draft in (None, True, False):
            with self.subTest(draft=draft):
                records = "" if draft is None else json.dumps(
                    {"tag_name": "v1.2.10", "draft": draft, "prerelease": False}
                )
                replies = [records, published] if draft is False else [records, "", published]
                with mock.patch.object(release, "gh", side_effect=replies) as command:
                    release.publish("v1.2.10", "example/components")
                operations = [call.args[:2] for call in command.call_args_list]
                if draft is None:
                    self.assertIn(("release", "create"), operations)
                    self.assertIn("--verify-tag", command.call_args_list[1].args)
                elif draft:
                    self.assertIn(("release", "edit"), operations)
                else:
                    self.assertNotIn(("release", "create"), operations)

    def test_prerelease_is_not_silently_promoted(self):
        records = json.dumps({"tag_name": "v1.2.10", "draft": False, "prerelease": True})
        with mock.patch.object(release, "gh", return_value=records) as command:
            with self.assertRaisesRegex(RuntimeError, "prerelease"):
                release.publish("v1.2.10", "example/components")
        self.assertEqual(command.call_count, 1)


if __name__ == "__main__":
    unittest.main()
