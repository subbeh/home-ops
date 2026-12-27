#!/usr/bin/env python3
# Self-test for the hermes scripts' shared profile_io: key parsing, retries, what counts as an outage, and push. Run with `just docs-test`.
import http.client
import io
import json
import pathlib
import sys
import tempfile
import unittest
import urllib.error
from unittest import mock

# The dir is copied to the vps as-is, so keep __pycache__ out of it.
sys.dont_write_bytecode = True
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "ansible/services/data/hermes"))
import profile_io  # noqa: E402


def short_response():
    """A real HTTPResponse whose body stops before its Content-Length."""
    raw = b'HTTP/1.1 200 OK\r\nContent-Length: 9214\r\n\r\n{"workflow_runs": ['
    resp = http.client.HTTPResponse(mock.Mock(makefile=lambda *a: io.BytesIO(raw)))
    resp.begin()
    return resp


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        home = pathlib.Path(tmp.name)
        (home / ".env").write_text('# GITHUB_ACTIONS_TOKEN=comment\nGITHUB_ACTIONS_TOKEN=stale\n\n# BEGIN ANSIBLE MANAGED\nGITHUB_ACTIONS_TOKEN="a=b"\n')
        for patch in (mock.patch.object(profile_io, "HOME", home), mock.patch.object(profile_io.time, "sleep")):
            patch.start()
            self.addCleanup(patch.stop)

    def urlopen(self, *answers):
        patch = mock.patch.object(profile_io.urllib.request, "urlopen", side_effect=answers)
        self.addCleanup(patch.stop)
        return patch.start()

    def status(self, code):
        error = urllib.error.HTTPError("url", code, "", {}, io.BytesIO())
        self.addCleanup(error.close)
        return error


class Read(Base):
    def test_cut_body_succeeds_on_retry(self):
        urlopen = self.urlopen(short_response(), io.BytesIO(b"ok"))
        self.assertEqual(profile_io.read("https://x"), "ok")
        self.assertEqual(urlopen.call_count, 2)

    def test_an_outage_is_unavailable(self):
        for fail in (short_response, ConnectionResetError, TimeoutError, lambda: urllib.error.URLError("refused"), lambda: self.status(502)):
            urlopen = self.urlopen(fail(), fail())
            with self.assertRaises(profile_io.Unavailable):
                profile_io.read("https://x")
            self.assertEqual(urlopen.call_count, profile_io.TRIES)

    def test_bad_key_raises_without_retry(self):
        urlopen = self.urlopen(self.status(401))
        with self.assertRaises(urllib.error.HTTPError):
            profile_io.read("https://x")
        self.assertEqual(urlopen.call_count, 1)


class GitHub(Base):
    def test_sends_the_managed_key_but_not_past_a_redirect(self):
        urlopen = self.urlopen(io.BytesIO(b"[]"))
        profile_io.github("/pulls")
        req = urlopen.call_args.args[0]
        self.assertEqual(req.unredirected_hdrs["Authorization"], "Bearer a=b")
        self.assertNotIn("Authorization", req.headers)

    def test_graphql_errors_come_with_a_200(self):
        errors = [{"message": "no access"}]
        self.urlopen(io.BytesIO(json.dumps({"data": {"r0": None}, "errors": errors}).encode()), io.BytesIO(json.dumps({"errors": errors}).encode()))
        self.assertEqual(profile_io.graphql("{ q }"), ({"r0": None}, ["no access"]))
        with self.assertRaisesRegex(RuntimeError, "no access"):
            profile_io.graphql("{ q }")


class Push(unittest.TestCase):
    def test_sends_to_the_push_target(self):
        with mock.patch.object(profile_io.subprocess, "run") as run:
            run.return_value.returncode = 0
            profile_io.push("hi")
        self.assertEqual(run.call_args.args[0], ["hermes", "send", "-t", "push", "hi"])


if __name__ == "__main__":
    unittest.main()
