#!/usr/bin/env python3
# Self-test for the hermes hosts-update-results job: one notice per round, once every run has ended.
# Run with `just docs-test`.
import contextlib
import importlib
import io
import json
import pathlib
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

# Keep __pycache__ out of the dir Ansible ships from.
sys.dont_write_bytecode = True

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "ansible/services/data/hermes"))
results = importlib.import_module("hosts-update-results")


def task(id, status, host, hours=0, alias="hosts-update"):
    at = (datetime.now(timezone.utc) - timedelta(hours=hours)).strftime("%Y-%m-%dT%H:%M:%S.123456789Z")
    return {"id": id, "status": status, "tpl_alias": alias, "params": {"limit": [host]}, "created": at,
            "start": None if status == "waiting" else at}


class Main(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        results.SEEN = pathlib.Path(tmp.name) / "seen.json"
        results.SEEN.write_text("10")

    def tick(self, *tasks):
        out = io.StringIO()
        with (mock.patch.object(results.profile_io, "read", return_value=json.dumps(tasks)),
              mock.patch.object(results.profile_io, "key", return_value="t"), contextlib.redirect_stdout(out)):
            results.main()
        return out.getvalue()

    def test_one_notice_once_every_run_has_ended(self):
        done, old = task(11, "success", "nuc-svc"), task(9, "error", "pve-nas")
        for status in ("waiting", "running"):
            self.assertEqual(self.tick(task(12, status, "nas-svc"), done, old), "")
        ended = (task(12, "error", "nas-svc"), done, old, task(13, "error", "x", alias="services"))
        self.assertEqual(self.tick(*ended), "Host updates finished:\n✅ nuc-svc\n"
                         "❌ nas-svc: failed https://semaphore.vps.sbbh.cloud/project/1/history?t=12\n")
        self.assertEqual(self.tick(*ended), "")

    def test_a_vps_run_that_never_ends_is_reported_as_unknown(self):
        self.assertEqual(self.tick(task(11, "running", "vps", hours=2)), "")
        self.assertIn("❌ vps: no result (may have gone through", self.tick(task(11, "running", "vps", hours=4)))

    def test_first_run_reports_no_old_ones(self):
        results.SEEN.unlink()
        self.assertEqual(self.tick(task(11, "error", "vps")), "")
        self.assertEqual(self.tick(task(11, "error", "vps")), "")

    def test_semaphore_down_stays_silent(self):
        with mock.patch.object(results.profile_io, "Unavailable", ConnectionError), \
             mock.patch.object(results.profile_io, "key", return_value="t"), \
             mock.patch.object(results.profile_io, "read", side_effect=ConnectionError):
            results.main()
        self.assertEqual(results.SEEN.read_text(), "10")


if __name__ == "__main__":
    unittest.main()
