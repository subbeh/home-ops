#!/usr/bin/env python3
# Self-test for the hermes weekly-releases script's window, extra repos and empty week. Run with `just docs-test`.
import contextlib
import importlib
import io
import pathlib
import sys
import unittest
from datetime import datetime
from unittest import mock

# The script's dir is copied to the vps as-is, so keep __pycache__ out of it.
sys.dont_write_bytecode = True
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "ansible/services/data/hermes"))
wr = importlib.import_module("weekly-releases")


class Week(unittest.TestCase):
    def test_a_late_rerun_covers_the_same_week(self):
        for now in (datetime(2026, 12, 14, 7, 1), datetime(2026, 12, 14, 12, 30), datetime(2026, 12, 17, 6, 0)):
            self.assertEqual(wr.week_start(now), datetime(2026, 12, 7, 7))


class Main(unittest.TestCase):
    def run_main(self, published):
        node = {"tagName": "v2", "url": "https://x/v2", "isDraft": False, "isPrerelease": False, "publishedAt": published, "description": "Adds X"}

        def fetch(_, query):
            if query == wr.releases.FILES:
                return {"repository": None}
            return {f"r{i}": {"releases": {"nodes": [node]}} for i in range(1 + len(wr.EXTRA))}

        out = io.StringIO()
        with mock.patch.object(wr.releases, "read_token", return_value="t"), mock.patch.object(wr.releases, "fetch", fetch), \
                mock.patch.object(wr.releases, "upstreams", return_value={"app": ("me/app", "")}), \
                mock.patch.object(wr.alerts, "post") as post, contextlib.redirect_stdout(out):
            wr.main()
        return out.getvalue(), post

    def test_lists_services_and_extra_repos(self):
        out, post = self.run_main("2999-01-01T00:00:00Z")
        self.assertEqual([l.split(" v2")[0] for l in out.splitlines() if l.startswith("- ")], ["- app", "- Claude Code", "- agent-manager"])
        post.assert_not_called()

    def test_empty_week_posts_one_line_and_skips_the_model(self):
        out, post = self.run_main("2000-01-01T00:00:00Z")
        post.assert_called_once_with("discord", "New releases of your Services in the past week: none.")
        self.assertEqual(out, '{"wakeAgent": false}\n')


if __name__ == "__main__":
    unittest.main()
