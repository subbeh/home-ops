#!/usr/bin/env python3
# Self-test for the hermes actions-failures pre-check's handling of failed GitHub reads. Run with `just docs-test`.
import contextlib
import importlib
import io
import pathlib
import sys
import unittest
import urllib.error
from unittest import mock

# The script's dir is copied to the vps as-is, so keep __pycache__ out of it.
sys.dont_write_bytecode = True
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "ansible/services/data/hermes"))
af = importlib.import_module("actions-failures")


class Main(unittest.TestCase):
    def test_an_outage_stays_quiet(self):
        out = io.StringIO()
        with mock.patch.object(af.profile_io, "github", side_effect=af.profile_io.Unavailable), contextlib.redirect_stdout(out):
            af.main()
        self.assertEqual(out.getvalue(), '{"wakeAgent": false}\n')

    def test_a_bad_token_fails_the_job(self):
        denied = urllib.error.HTTPError("url", 401, "Unauthorized", {}, io.BytesIO())
        self.addCleanup(denied.close)
        with mock.patch.object(af.profile_io, "github", side_effect=denied), self.assertRaises(urllib.error.HTTPError):
            af.main()


if __name__ == "__main__":
    unittest.main()
