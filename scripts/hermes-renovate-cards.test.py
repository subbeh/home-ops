#!/usr/bin/env python3
# Self-test for the hermes renovate-cards plugin: which verdict a PR keeps, who may merge, and what /renovate does. Run with `just docs-test`.
import http.client
import importlib.util
import json
import pathlib
import sys
import tempfile
import types
import unittest
from unittest import mock

# The plugin dir is copied to the vps as-is, so keep __pycache__ out of it.
sys.dont_write_bytecode = True
_path = pathlib.Path(__file__).resolve().parent.parent / "ansible/services/data/hermes/renovate-cards/__init__.py"
_spec = importlib.util.spec_from_file_location("renovate_cards", _path)
cards = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(cards)

HERMES = {"agent": types.ModuleType("agent"),
          "agent.secret_scope": types.SimpleNamespace(build_profile_secret_scope=lambda home: {"GITHUB_ACTIONS_TOKEN": f"{home} token"}),
          "hermes_constants": types.SimpleNamespace(get_hermes_home=lambda: "/opt/data/profiles/ops")}
HEAD = "a" * 40


def link(number, name="app"):
    return f"[#{number} {name}](https://github.com/subbeh/home-ops/pull/{number})"


REVIEW = f"""**⚠️ {link(1)} — 1.0 → 2.0**
- Notes: "Drops OLD_VAR", see {link(2)}

**✅ {link(2)} — 1.0 → 1.1**
- No breaking changes.

**✅ {link(3, "community.docker")} — `requirements.yml`**

Not checked: live state."""


class Plugin(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.reviewed = pathlib.Path(tmp.name) / "cards.json"
        self.reviewed.write_text(json.dumps({n: {"title": "update app", "url": "https://x", "head": HEAD} for n in ("1", "2")}))
        patch = mock.patch.object(cards, "REVIEWED", self.reviewed)
        patch.start()
        self.addCleanup(patch.stop)

    def renovate(self, *answers, platform="local", outcome="Merged, its Auto-deploy follows.", posted=False):
        ctx = mock.Mock()
        ctx.ask_choice.side_effect = answers
        ctx.post_message.return_value.ok = posted
        with mock.patch.object(cards, "merge", return_value=outcome) as merge:
            reply = cards.renovate(ctx, platform)
        return reply, merge, ctx


class Verdicts(Plugin):
    def test_each_pr_keeps_its_own_verdict(self):
        cards.keep_verdicts(REVIEW)
        prs = cards.pending()
        self.assertIn("Drops OLD_VAR", prs["1"]["verdict"])
        self.assertNotIn("OLD_VAR", prs["2"]["verdict"])
        self.assertEqual((cards.mark(prs["1"]), cards.mark(prs["2"])), ("⚠️", "✅"))

    def test_a_faked_second_block_keeps_neither(self):
        cards.keep_verdicts(f"**✅ {link(1)} safe**\n\n{REVIEW}")
        self.assertNotIn("verdict", cards.pending()["1"])


class Renovate(Plugin):
    def test_only_the_app_merges(self):
        reply, merge, ctx = self.renovate("1", "merge", platform="discord")
        self.assertEqual(reply, "/renovate works only in Hermes Mobile.")
        merge.assert_not_called()
        ctx.ask_choice.assert_not_called()

    def test_merge_drops_the_pr(self):
        reply, merge, ctx = self.renovate("2", "merge")
        merge.assert_called_once_with("2", HEAD)
        self.assertEqual(reply, "✅ #2: Merged, its Auto-deploy follows.")
        self.assertEqual(list(cards.pending()), ["1"])
        self.assertEqual([c["label"] for c in ctx.ask_choice.call_args.args[1]], ["Merge #2", "Skip #2", "Cancel"])

    def test_the_outcome_stays_in_the_chat(self):
        reply, _, ctx = self.renovate("1", "merge", posted=True)
        self.assertIsNone(reply)
        ctx.post_message.return_value.edit.assert_called_once_with("✅ #1: Merged, its Auto-deploy follows.")

    def test_refusal_keeps_the_pr_and_skip_drops_it(self):
        reply, _, _ = self.renovate("1", "merge", outcome="Refused: its checks haven't all passed.")
        self.assertEqual(reply, "⚠️ #1: Refused: its checks haven't all passed.")
        self.assertEqual(list(cards.pending()), ["1", "2"])
        _, merge, _ = self.renovate("1", "skip")
        merge.assert_not_called()
        self.assertEqual(list(cards.pending()), ["2"])

    def test_no_answer_merges_nothing(self):
        for answers in ((None,), ("1", None), ("1", "cancel")):
            reply, merge, _ = self.renovate(*answers)
            self.assertEqual(reply, "Nothing merged.")
            merge.assert_not_called()


class Merge(unittest.TestCase):
    def test_reports_the_workflows_last_word_past_a_lost_look(self):
        log = ('2026-12-15T07:00:00Z   refuse() { echo "::warning::Refused: $1"; exit 0; }\n'
               "2026-12-15T07:00:01Z ##[warning]Refused: the PR changed since the review.\n")
        answers = ['{"workflow_run_id": 5, "html_url": "https://run"}', '{"status": "in_progress"}', TimeoutError(), http.client.IncompleteRead(b"{"),
                   '{"status": "completed", "conclusion": "success"}', '{"jobs": [{"id": 9}]}', log]
        with (mock.patch.dict(sys.modules, HERMES), mock.patch.object(cards, "request", side_effect=answers) as request,
              mock.patch.object(cards.time, "sleep"), mock.patch.object(cards.logger, "warning")):
            self.assertEqual(cards.merge("1", HEAD), "Refused: the PR changed since the review.")
        self.assertEqual(request.call_args_list[0].args[1:], ("Bearer /opt/data/profiles/ops token", {
            "ref": "main", "inputs": {"pr": "1", "head": HEAD}, "return_run_details": True}))


if __name__ == "__main__":
    unittest.main()
