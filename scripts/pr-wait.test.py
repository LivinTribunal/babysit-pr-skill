#!/usr/bin/env python3
"""Focused behavioral tests for pr-wait's green gate."""

from __future__ import annotations

import contextlib
import importlib.machinery
import importlib.util
import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


SCRIPT = Path(__file__).with_name("pr-wait")
LOADER = importlib.machinery.SourceFileLoader("pr_wait", str(SCRIPT))
SPEC = importlib.util.spec_from_loader(LOADER.name, LOADER)
assert SPEC is not None
pr_wait = importlib.util.module_from_spec(SPEC)
LOADER.exec_module(pr_wait)


def pr_payload() -> pr_wait.Json:
    return {
        "url": "https://github.com/acme/repo/pull/7",
        "state": "OPEN",
        "headRefOid": "abcdef0123456789",
        "baseRefName": "main",
        "mergeStateStatus": "CLEAN",
        "baseRef": {"target": {"oid": None}},
        "author": {"login": "author", "__typename": "User"},
        "viewer": "viewer",
        "comments": {"nodes": []},
        "reviews": {"nodes": []},
        "reviewThreads": {"nodes": []},
    }


def check(name: str, bucket: str, workflow: str = "CI") -> pr_wait.Json:
    return {
        "name": name,
        "bucket": bucket,
        "link": f"https://example.test/{name}",
        "description": "",
        "workflow": workflow,
    }


class WatcherGreenGateTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmpdir = tempfile.TemporaryDirectory()
        self.state_dir = Path(self.tmpdir.name)
        self.state_patch = patch.object(pr_wait, "STATE_DIR", self.state_dir)
        self.state_patch.start()
        self.addCleanup(self.state_patch.stop)
        self.addCleanup(self.tmpdir.cleanup)

    def watcher(
        self, required: set[str], checks: dict[str, pr_wait.Json], ci_workflows: tuple[str, ...] = ("CI",)
    ) -> pr_wait.Watcher:
        watcher = pr_wait.Watcher("acme/repo", 7, "green", 5, ci_workflows)
        required_patch = patch.object(pr_wait, "required_checks", return_value=required)
        required_patch.start()
        self.addCleanup(required_patch.stop)
        watcher.fetch_pr = pr_payload
        watcher.fetch_checks = lambda: checks
        return watcher

    def poll_until_exit(self, watcher: pr_wait.Watcher, polls: int = 2) -> tuple[int | None, str]:
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            try:
                for _ in range(polls):
                    watcher.poll()
            except SystemExit as exit_error:
                return exit_error.code, output.getvalue()
        return None, output.getvalue()

    def test_required_green_ci_red_is_not_green(self) -> None:
        watcher = self.watcher(
            {"policy"},
            {
                "policy": check("policy", "pass", "policy-bot"),
                "CI / unit": check("CI / unit", "fail"),
            },
        )

        code, output = self.poll_until_exit(watcher)

        self.assertEqual(1, code)
        self.assertIn("gating check failed: CI / unit", output)
        self.assertNotIn("green on", output)

    def test_missing_required_check_stays_pending(self) -> None:
        watcher = self.watcher(
            {"policy"},
            {"CI / unit": check("CI / unit", "pass")},
        )

        code, output = self.poll_until_exit(watcher)

        self.assertIsNone(code)
        self.assertNotIn("green on", output)

    def test_required_green_before_ci_appears_stays_pending(self) -> None:
        watcher = self.watcher(
            {"policy"},
            {"policy": check("policy", "pass", "policy-bot")},
        )

        code, output = self.poll_until_exit(watcher)

        self.assertIsNone(code)
        self.assertNotIn("green on", output)

    def test_required_and_ci_green_complete(self) -> None:
        watcher = self.watcher(
            {"policy"},
            {
                "policy": check("policy", "pass", "policy-bot"),
                "CI / unit": check("CI / unit", "pass"),
            },
        )

        code, output = self.poll_until_exit(watcher)

        self.assertEqual(0, code)
        self.assertIn("green on abcdef0", output)

    def test_ci_is_the_fallback_without_required_checks(self) -> None:
        watcher = self.watcher(set(), {"CI / unit": check("CI / unit", "pass")})

        code, output = self.poll_until_exit(watcher)

        self.assertEqual(0, code)
        self.assertIn("green on abcdef0", output)

    def test_required_checks_alone_gate_without_ci_workflow(self) -> None:
        watcher = self.watcher(
            {"policy"},
            {
                "policy": check("policy", "pass", "policy-bot"),
                "CI / unit": check("CI / unit", "fail"),
            },
            ci_workflows=(),
        )

        code, output = self.poll_until_exit(watcher)

        self.assertEqual(0, code)
        self.assertIn("green on abcdef0", output)

    def test_every_check_gates_with_neither(self) -> None:
        watcher = self.watcher(set(), {"lint": check("lint", "fail", "Lint")}, ci_workflows=())

        code, output = self.poll_until_exit(watcher)

        self.assertEqual(1, code)
        self.assertIn("gating check failed: lint", output)


if __name__ == "__main__":
    unittest.main()
