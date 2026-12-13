#!/usr/bin/env python3
# Self-test for the hermes actions-failures pre-check's handling of failed GitHub reads. Run with `just docs-test`.
import http.client
import importlib.util
import io
import os
import pathlib
import sys
import unittest
import urllib.error
from contextlib import redirect_stdout
from unittest import mock

# The script's dir is copied to the vps as-is, so keep __pycache__ out of it.
sys.dont_write_bytecode = True
_path = pathlib.Path(__file__).resolve().parent.parent / "ansible/services/data/hermes/actions-failures.py"
_spec = importlib.util.spec_from_file_location("actions_failures", _path)
af = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(af)

def short_response():
    """A real HTTPResponse whose body stops before its Content-Length."""
    raw = b'HTTP/1.1 200 OK\r\nContent-Length: 9214\r\n\r\n{"workflow_runs": ['
    resp = http.client.HTTPResponse(mock.Mock(makefile=lambda *a: io.BytesIO(raw)))
    resp.begin()
    return resp


class Response(io.BytesIO):
    def __init__(self, error=None):
        super().__init__(b'{"workflow_runs": []}')
        self.error = error

    def read(self, *args):
        if self.error:
            raise self.error
        return super().read(*args)


@mock.patch.dict(os.environ, {"GITHUB_ACTIONS_TOKEN": "t"})
@mock.patch.object(af.time, "sleep")
class Reads(unittest.TestCase):
    def test_cut_body_succeeds_on_retry(self, _):
        with mock.patch.object(af.urllib.request, "urlopen", side_effect=[short_response(), Response()]) as urlopen:
            self.assertEqual(af.failed_runs(), {})
        self.assertEqual(urlopen.call_count, 2)

    def test_cut_every_time_stays_quiet(self, _):
        for response in (short_response, lambda: Response(ConnectionResetError()), lambda: Response(TimeoutError())):
            out = io.StringIO()
            with mock.patch.object(af.urllib.request, "urlopen", side_effect=lambda *a, **k: response()) as urlopen:
                with redirect_stdout(out):
                    af.main()
            self.assertEqual(out.getvalue(), '{"wakeAgent": false}\n')
            self.assertEqual(urlopen.call_count, af.TRIES)

    def test_bad_token_raises_without_retry(self, _):
        denied = urllib.error.HTTPError("url", 401, "Unauthorized", {}, io.BytesIO())
        self.addCleanup(denied.close)
        with mock.patch.object(af.urllib.request, "urlopen", side_effect=denied) as urlopen:
            with self.assertRaises(urllib.error.HTTPError):
                af.main()
        self.assertEqual(urlopen.call_count, 1)


if __name__ == "__main__":
    unittest.main()
