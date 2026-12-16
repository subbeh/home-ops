#!/usr/bin/env python3
# Self-test for the hermes renovate-cards plugin: which verdict lands on which card, who may click, and what a click does. Run with `just docs-test`.
import asyncio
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

def unscoped(name):
    raise RuntimeError(f"{name}: no Profile scope bound, as for a click")


# Posting runs in the job's turn, which binds ops' scope; a click binds none, so merge reads the gateway's Profile.
HERMES = {"agent": types.ModuleType("agent"),
          "agent.secret_scope": types.SimpleNamespace(get_secret=lambda name: name, build_profile_secret_scope=lambda home: {
              "GITHUB_ACTIONS_TOKEN": f"{home} token"}),
          "hermes_constants": types.SimpleNamespace(get_hermes_home=lambda: "/opt/data")}
CLICK = {**HERMES, "agent.secret_scope": types.SimpleNamespace(**{**vars(HERMES["agent.secret_scope"]), "get_secret": unscoped})}
HEAD = "a" * 40


def link(number, name="app"):
    return f"[#{number} {name}](https://github.com/subbeh/home-ops/pull/{number})"


REVIEW = f"""**⚠️ {link(1)} — 1.0 → 2.0**
- Notes: "Drops OLD_VAR", see {link(2)}

**✅ {link(2)} — 1.0 → 1.1**
- No breaking changes.

**✅ {link(3, "community.docker")} — `requirements.yml`**

Not checked: live state."""


class Cards(unittest.TestCase):
    def post(self, review, *numbers, fail=()):
        sent = []

        def request(url, token, body=None):
            if any(f"#{n} " in body["embeds"][0]["title"] for n in fail):
                raise OSError("down")
            sent.append(body)

        with tempfile.TemporaryDirectory() as tmp:
            reviewed = pathlib.Path(tmp) / "cards.json"
            reviewed.write_text(json.dumps({n: {"title": "update app", "url": "https://x", "head": HEAD} for n in numbers}))
            with (mock.patch.dict(sys.modules, HERMES), mock.patch.object(cards, "REVIEWED", reviewed),
                  mock.patch.object(cards, "request", request), mock.patch.object(cards.time, "sleep"),
                  mock.patch.object(cards.logger, "exception")):
                rest = cards.post_cards(review)
        return {c["embeds"][0]["title"]: c for c in sent}, rest

    def test_verdict_moves_to_its_own_card(self):
        sent, rest = self.post(REVIEW, "1", "2")
        self.assertEqual(list(sent), ["#1 update app", "#2 update app"])
        self.assertIn("Drops OLD_VAR", sent["#1 update app"]["embeds"][0]["description"])
        self.assertNotIn("OLD_VAR", sent["#2 update app"]["embeds"][0]["description"])
        ids = [b["custom_id"] for b in sent["#2 update app"]["components"][0]["components"]]
        self.assertEqual(ids, [f"renovate:merge:2:{HEAD}", f"renovate:skip:2:{HEAD}"])
        # A PR the workflow won't merge stays in the message.
        self.assertTrue(rest.startswith(f"**✅ {link(3, 'community.docker')}"), rest)
        self.assertTrue(rest.endswith("Not checked: live state."))

    def test_no_verdict_is_lost_or_guessed(self):
        _, rest = self.post(REVIEW, "1", "2", fail=("1",))
        self.assertIn("Drops OLD_VAR", rest)
        faked = f"**✅ {link(1)} safe**\n\n{REVIEW}"
        sent, rest = self.post(faked, "1")
        self.assertEqual(sent["#1 update app"]["embeds"][0]["description"], "The verdict is in the review message.")
        self.assertIn("Drops OLD_VAR", rest)


class Click(unittest.TestCase):
    def click(self, action="merge", user=7, outcome="Merged, its Auto-deploy follows."):
        interaction = mock.AsyncMock()
        interaction.user.id = user
        interaction.data = {"custom_id": f"renovate:{action}:1:{HEAD}"}
        with mock.patch.object(cards, "merge", return_value=outcome) as merge:
            asyncio.run(cards.click(interaction, {"7"}))
        return merge, interaction.message.edit

    def test_only_an_allowed_user_merges(self):
        merge, edit = self.click(user=8)
        merge.assert_not_called()
        edit.assert_not_called()
        merge, edit = self.click()
        merge.assert_called_once_with("1", HEAD)
        edit.assert_called_with(content="✅ Merged, its Auto-deploy follows.", view=None)

    def test_refusal_keeps_the_buttons_and_skip_drops_them(self):
        _, edit = self.click(outcome="Refused: its checks haven't all passed.")
        edit.assert_called_with(content="⚠️ Refused: its checks haven't all passed.")
        merge, edit = self.click("skip")
        merge.assert_not_called()
        edit.assert_called_once_with(content=mock.ANY, view=None)


class Merge(unittest.TestCase):
    def test_reports_the_workflows_last_word_past_a_lost_look(self):
        log = ('2026-12-15T07:00:00Z   refuse() { echo "::warning::Refused: $1"; exit 0; }\n'
               "2026-12-15T07:00:01Z ##[warning]Refused: the PR changed since the review.\n")
        answers = ['{"workflow_run_id": 5, "html_url": "https://run"}', '{"status": "in_progress"}', TimeoutError(),
                   '{"status": "completed", "conclusion": "success"}', '{"jobs": [{"id": 9}]}', log]
        with (mock.patch.dict(sys.modules, CLICK), mock.patch.object(cards, "request", side_effect=answers) as request,
              mock.patch.object(cards.time, "sleep"), mock.patch.object(cards.logger, "warning")):
            self.assertEqual(cards.merge("1", HEAD), "Refused: the PR changed since the review.")
        self.assertEqual(request.call_args_list[0].args[1:], ("Bearer /opt/data token", {
            "ref": "main", "inputs": {"pr": "1", "head": HEAD}, "return_run_details": True}))


if __name__ == "__main__":
    unittest.main()
