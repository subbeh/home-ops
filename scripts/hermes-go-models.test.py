#!/usr/bin/env python3
# Self-test for the hermes go-models script: what counts as news. Run with `just docs-test`.
import contextlib
import copy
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
gm = importlib.import_module("go-models")


def model(id, price=0.15, go=100, plus=200):
    return {"id": id, "type": "chat", "name": id, "canonical_id": f"x/{id}", "family": "flash", "release_date": "2026-10-17",
            "cost": {"text": {"input": {"price": price, "cache": {"read": 0.003}}, "output": {"price": 0.6}}},
            "go": {"monthly_usage": {"go": go, "go-plus": plus}, "training": False}}


class Run(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.seen = pathlib.Path(tmp.name) / "seen.json"
        self.catalog = [model("flash-1")]

    def run_main(self):
        out = io.StringIO()
        with mock.patch.object(gm, "SEEN", self.seen), mock.patch.object(gm.usage, "console", return_value={"product": "go"}), \
                mock.patch.object(gm.usage, "catalog", lambda: copy.deepcopy(self.catalog)), \
                mock.patch.object(gm.profile_io, "profile_model", return_value="flash-1"), \
                mock.patch.object(gm.profile_io, "HOME", self.seen.parent), contextlib.redirect_stdout(out):
            gm.main()
        return out.getvalue()

    def test_unlisted_profile_model_is_reported_once(self):
        old = {"models": {"flash-2": gm.facts(model("flash-2"))}, "mismatches": ["- x"]}  # the state file before "missing"
        self.seen.write_text(json.dumps(old))
        self.catalog = [model("flash-2")]
        self.assertIn("Profiles whose model isn't listed:\n- default: flash-1\n", self.run_main())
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


if __name__ == "__main__":
    unittest.main()
