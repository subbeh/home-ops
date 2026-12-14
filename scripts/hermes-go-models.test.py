#!/usr/bin/env python3
# Self-test for the hermes go-models script: what counts as news, and the Langfuse price check. Run with `just docs-test`.
import contextlib
import copy
import importlib
import io
import pathlib
import sys
import tempfile
import unittest
from unittest import mock

# The script's dir is copied to the vps as-is, so keep __pycache__ out of it.
sys.dont_write_bytecode = True
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "ansible/services/data/hermes"))
gm = importlib.import_module("go-models")


def model(id, price=0.15, go=100, plus=200):
    return {"id": id, "type": "chat", "name": id, "canonical_id": f"x/{id}", "family": "flash", "release_date": "2026-10-17",
            "cost": {"text": {"input": {"price": price, "cache": {"read": 0.003}}, "output": {"price": 0.6}}},
            "go": {"monthly_usage": {"go": go, "go-plus": plus}, "training": False}}


def definition(id, price=0.15, start=None):
    prices = {"input": price, "output": 0.6, "output_reasoning_tokens": 0.6, "cache_read_input_tokens": 0.003}
    return {"matchPattern": f"(?i)^(opencode-go/)?{id}$", "startDate": start, "prices": {k: {"price": v / 1e6} for k, v in prices.items()}}


class Run(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.seen = pathlib.Path(tmp.name) / "seen.json"
        self.catalog, self.defs = [model("flash-1")], [definition("flash-1")]

    def run_main(self):
        def get(url, key=None):
            return {"data": copy.deepcopy(self.catalog)} if url == gm.usage.MODELS else {"product": "go"}

        out = io.StringIO()
        with mock.patch.object(gm, "SEEN", self.seen), mock.patch.object(gm.usage, "read_key", return_value="k"), \
                mock.patch.object(gm.usage, "get", get), mock.patch.object(gm, "definitions", lambda: self.defs), \
                mock.patch.object(gm.alerts, "profile_model", return_value="flash-1"), \
                mock.patch.object(gm.alerts, "DATA", self.seen.parent), contextlib.redirect_stdout(out):
            gm.main()
        return out.getvalue()

    def test_first_run_reports_mismatches_once(self):
        self.defs = [definition("flash-1", price=0.3)]
        self.assertIn("- flash-1 input: Langfuse $0.3, OpenCode Go $0.15 per 1M tokens", self.run_main())
        self.assertEqual(self.run_main(), '{"wakeAgent": false}\n')

    def test_no_change_is_silent_and_a_change_is_not(self):
        self.assertEqual(self.run_main(), '{"wakeAgent": false}\n')
        self.catalog = [model("flash-1", go=50), model("flash-2")]
        out = self.run_main()
        self.assertIn("- CHANGED flash-1: allowance 100 -> 50", out)
        self.assertIn("- NEW flash-2: ", out)
        self.catalog = [model("flash-1", go=50, plus=1)]
        out = self.run_main()
        self.assertIn("- GONE flash-2", out)
        self.assertNotIn("CHANGED", out)  # another plan's allowance isn't news

    def test_price_definitions(self):
        models = {"flash-1": gm.facts(model("flash-1"))}
        other = {"matchPattern": "^flash-1$", "prices": {"input": {"price": 1}}}  # another tool's, not Go's
        self.assertEqual(gm.mismatches(models, [other], {"flash-1"}), ["- flash-1: a Profile runs it, but Langfuse has no price for it"])
        self.assertEqual(gm.mismatches(models, [other], set()), [])
        newest = [definition("flash-1", start="2026-12-01"), definition("flash-1", price=9)]
        self.assertEqual(gm.mismatches(models, newest, {"flash-1"}), [])


if __name__ == "__main__":
    unittest.main()
