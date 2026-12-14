#!/usr/bin/env python3
# Self-test for the hermes service-releases script's Service list and report. Run with `just docs-test`.
import contextlib
import importlib.util
import io
import pathlib
import sys
import tempfile
import unittest
from unittest import mock

# The script's dir is copied to the vps as-is, so keep __pycache__ out of it.
sys.dont_write_bytecode = True
ROOT = pathlib.Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location("service_releases", ROOT / "ansible/services/data/hermes/service-releases.py")
sr = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(sr)

SINCE = "2026-11-15T06:00:00Z"
NEW, OLD = "2026-11-15T20:00:00Z", "2026-11-14T20:00:00Z"
FILES = {
    "app.yaml": "# image: not/this\napp:\n  containers:\n    - name: app\n      image: ghcr.io/me/app:1.0@sha256:00\n    - image: mongo:8\n",
    "proxy.yaml": "proxy:\n  containers:\n    - image: traefik:v3\n",
    "odd.yaml": "odd:\n  containers:\n    - image: redis:8\n",
    "unifi.yaml": "unifi:\n  containers:\n    - image: lscr.io/linuxserver/unifi-network-application:10\n",
    "unused.yaml": "unused:\n  containers:\n    - image: me/unused:1\n",
}


def repo(inventory="      services: [app, proxy]\n      services_domain: x\n      services: [app, odd, unifi, hidden]\n"):
    return {"inventory": {"text": inventory}, "vars": {"text": "services_private: [hidden]\n"},
            "services": {"entries": [{"name": n, "object": {"text": t}} for n, t in FILES.items()] + [{"name": "tasks", "object": {}}]}}


def release(tag, at=NEW, pre=False, notes="Adds X"):
    return {"tagName": tag, "url": f"https://github.com/me/app/releases/tag/{tag}", "isDraft": False, "isPrerelease": pre, "publishedAt": at, "description": notes}


def data(*repos):
    return {f"r{i}": r if r is None else {"releases": {"nodes": r}} for i, r in enumerate(repos)}


class Upstreams(unittest.TestCase):
    def test_assigned_public_services(self):
        self.assertEqual(sr.upstreams(repo()), {"app": ("me/app", "1.0"), "proxy": ("traefik/traefik", "v3"), "odd": ("", "8"), "unifi": (None, "10")})

    def test_service_without_a_file_is_unknown(self):
        self.assertEqual(sr.upstreams(repo("services: [gone]\n")), {"gone": ("", "")})

    def test_block_list_raises(self):
        with self.assertRaises(ValueError):
            sr.upstreams(repo("      services: [app]\n      services:\n        - proxy\n"))

    def test_this_repo(self):
        real = {"inventory": {"text": (ROOT / "ansible/inventory.yml").read_text()}, "vars": {"text": (ROOT / "ansible/group_vars/all/services.yaml").read_text()},
                "services": {"entries": [{"name": p.name, "object": {"text": p.read_text()}} for p in (ROOT / "ansible/services").glob("*.yaml")]}}
        self.assertEqual([s for s, (r, _) in sr.upstreams(real).items() if r == ""], [])


class Report(unittest.TestCase):
    def test_only_new_stable_releases(self):
        out = sr.report({"app": ("me/app", "1.0")}, data([release("v3-rc1", pre=True), release("v2", notes="Adds X\n\n- new: Y"), release("v1", at=OLD)]), SINCE)
        self.assertEqual("\n".join(out), "New releases of your Services since yesterday (1):\n- app v2 https://github.com/me/app/releases/tag/v2\n  > Adds X\n  > \n  > - new: Y")

    def test_none_and_names_what_it_cannot_check(self):
        out = sr.report({"app": ("me/app", "1.0"), "odd": ("", "8"), "unifi": (None, "10"), "gone": ("me/gone", ""), "rolling": ("me/rolling", "")}, data([release("v1", at=OLD)], None, []), SINCE)
        self.assertEqual(out[0], "New releases of your Services since yesterday: none.")
        self.assertIn("no readable GitHub repo: odd, gone.", out[1])
        self.assertEqual(out[2], "No releases on GitHub to check: unifi, rolling.")

    def test_skips_older_branches_than_the_pin(self):
        def tags(pin, *nodes):
            return [l.split()[2] for l in sr.report({"app": ("me/app", pin)}, data(nodes), SINCE) if l.startswith("- app")]

        traefik = [release("v3.8.2"), release("v3.7.22"), release("v2.11.66"), release("v3.8.1", at=OLD)]
        self.assertEqual(tags("v3.8.1", *traefik), ["v3.8.2"])
        self.assertEqual(tags("v3.7.21", *traefik), ["v3.8.2", "v3.7.22"])
        # restic's image has its own version numbers, which say nothing about restic's.
        self.assertEqual(tags("1.8.2", release("v0.20.0"), release("v0.19.1", at=OLD)), ["v0.20.0"])

    def test_cuts_long_notes(self):
        out = sr.report({"app": ("me/app", "1.0")}, data([release("v2", notes="x" * 9000)]), SINCE)
        self.assertLess(len(out[2]), 4100)
        self.assertIn("[cut, the rest is at the link]", out[2])


class Main(unittest.TestCase):
    def test_unreadable_github_is_one_line(self):
        out = io.StringIO()
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(sr, "DATA", pathlib.Path(tmp)), \
                mock.patch.object(sr.urllib.request, "urlopen", side_effect=OSError), contextlib.redirect_stdout(out):
            (sr.DATA / ".env").write_text('GITHUB_ACTIONS_TOKEN="t"\n')
            sr.main()
        self.assertEqual(out.getvalue(), "GitHub unavailable: your Services' releases couldn't be read (OSError).\n")


if __name__ == "__main__":
    unittest.main()
