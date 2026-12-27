#!/usr/bin/env python3
# Self-test for the hermes renovate-reviews pre-check: which PRs it prints, and when again. Run with `just docs-test`.
import base64
import contextlib
import importlib
import io
import json
import pathlib
import sys
import tempfile
import unittest
from unittest import mock

# The script's dir is copied to the vps as-is, so keep __pycache__ out of it.
sys.dont_write_bytecode = True
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "ansible/services/data/hermes"))
rr = importlib.import_module("renovate-reviews")


def pr(number, change, automerge="Disabled by config. Please merge this manually.", login="renovate[bot]"):
    body = (f"| Package | Change |\n|---|---|\n| [app](https://x/app) | {change} |\n\n---\n\n### Release Notes\n\n"
            f"Drops [`OLD_VAR`](https://x/1)\n\n---\n\n### Configuration\n\n🚦 **Automerge**: {automerge}\n")
    return {"number": number, "title": f"update {number}", "html_url": f"https://x/pull/{number}", "user": {"login": login}, "body": body,
            "head": {"sha": f"sha{number}"}}


class Main(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.seen = pathlib.Path(tmp.name) / "seen.json"
        self.cards = pathlib.Path(tmp.name) / "cards.json"

    def run_main(self, *prs):
        def get(path):
            if path.startswith("/pulls?"):
                return json.dumps(prs)
            if path.startswith("/contents/"):
                return json.dumps({"content": base64.b64encode(b"OLD_VAR: 1").decode()})
            name = {"/pulls/8": "hermes", "/pulls/9": "semaphore"}.get(path.split("/files")[0], "app")
            return json.dumps([{"filename": f"ansible/services/{name}.yaml", "patch": "+image: app:2"}])

        out = io.StringIO()
        with mock.patch.object(rr.profile_io, "github", get), mock.patch.object(rr, "SEEN", self.seen), \
                mock.patch.object(rr, "CARDS", self.cards), contextlib.redirect_stdout(out):
            rr.main()
        *text, gate = out.getvalue().splitlines()
        return "\n".join(text), json.loads(gate)["wakeAgent"]

    def test_prints_only_manual_renovate_prs(self):
        text, wake = self.run_main(pr(1, "`1.0` → `2.0`"), pr(2, "`1.0` → `1.1`", "Enabled."), pr(3, "`1.0` → `2.0`", login="stranger"))
        self.assertTrue(wake)
        self.assertEqual([l for l in text.splitlines() if l.startswith("# PR")], ["# PR 1: update 1"])
        for part in ("Drops [`OLD_VAR`]\n", "+image: app:2", "OLD_VAR: 1"):
            self.assertIn(part, text)
        self.assertNotIn("Automerge", text)

    def test_reviews_again_only_for_a_new_version(self):
        self.run_main(pr(1, "`1.0` → `2.0`"), pr(2, " → `651adb4`"))
        self.assertEqual(self.run_main(pr(1, "`1.0` → `2.0`"), pr(2, " → `5e00373`")), ("", False))
        text, wake = self.run_main(pr(1, "`1.0` → `2.1`"), pr(2, " → `5e00373`"))
        self.assertTrue(wake)
        self.assertIn("# PR 1:", text)
        self.assertNotIn("# PR 2:", text)

    def test_cards_only_what_the_workflow_merges(self):
        self.run_main(*(pr(n, "`1.0` → `2.0`") for n in (1, 8, 9)))
        self.assertEqual(json.loads(self.cards.read_text()), {"1": {"title": "update 1", "url": "https://x/pull/1", "head": "sha1"}})

    def test_offers_a_pr_until_it_closes_or_changes(self):
        self.run_main(pr(1, "`1.0` → `2.0`"), pr(2, "`1.0` → `2.0`"))
        self.cards.write_text(json.dumps({"1": {"head": "sha1", "verdict": "✅"}}))  # 2 was skipped
        self.run_main(pr(1, "`1.0` → `2.0`"), pr(2, "`1.0` → `2.0`"))
        self.assertEqual(json.loads(self.cards.read_text()), {"1": {"head": "sha1", "verdict": "✅"}})
        self.run_main(pr(2, "`1.0` → `2.1`"))
        self.assertEqual(list(json.loads(self.cards.read_text())), ["2"])


if __name__ == "__main__":
    unittest.main()
