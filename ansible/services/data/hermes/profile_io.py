"""What a Profile's scripts share: its keys, HTTP reads and push notices.

A script can import only from its own Profile's scripts dir, so hermes.yaml ships this file into each.
"""

import base64
import http.client
import json
import re
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

HOME = Path(__file__).resolve().parent.parent
REPO = "subbeh/home-ops"
# Two reads at their slowest fit the terminal tool's 180 s, which some scripts run in.
TRIES = 2
TIMEOUT = 30


class Unavailable(Exception):
    """The other side is down or the connection failed. A 4xx, such as a bad key, stays an HTTPError."""


def key(name):
    """A key from the Profile's .env; cron scripts get a scrubbed env, without it."""
    env = dict(l.strip().split("=", 1) for l in (HOME / ".env").read_text().splitlines() if "=" in l and l[0] != "#")
    return env[name].strip('"')


def read(url, auth=None, body=None):
    # Cloudflare blocks urllib's default User-Agent.
    req = urllib.request.Request(url, json.dumps(body).encode() if body else None, {"User-Agent": "hermes-profile-io"})
    if auth:
        # Unredirected: GitHub's log endpoint redirects to blob storage, which must not get the token.
        req.add_unredirected_header("Authorization", auth)
    for attempt in range(1, TRIES + 1):
        try:
            with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
                return resp.read().decode("utf-8", "replace")
        except (OSError, http.client.HTTPException) as e:  # a cut response is no OSError
            if isinstance(e, urllib.error.HTTPError) and e.code < 500:
                raise
            if attempt == TRIES:
                raise Unavailable(f"{type(e).__name__}: {e}") from e
            time.sleep(1)


def github(path):
    """GitHub's REST answer for a path under the home-ops repo."""
    return read(f"https://api.github.com/repos/{REPO}{path}", f"Bearer {key('GITHUB_ACTIONS_TOKEN')}")


def graphql(query):
    """GitHub's data, and the messages of its partial errors: those come with a 200, beside a null node."""
    body = json.loads(read("https://api.github.com/graphql", f"Bearer {key('GITHUB_ACTIONS_TOKEN')}", {"query": query}))
    if not body.get("data"):
        raise RuntimeError(body["errors"][0].get("message"))
    return body["data"], [e.get("message", "") for e in body.get("errors", [])]


def langfuse(path, params):
    token = f"{key('HERMES_LANGFUSE_PUBLIC_KEY')}:{key('HERMES_LANGFUSE_SECRET_KEY')}"
    url = f"https://cloud.langfuse.com/api/public/{path}?{urllib.parse.urlencode(params)}"
    return json.loads(read(url, "Basic " + base64.b64encode(token.encode()).decode()))


def push(text):
    r = subprocess.run(["hermes", "send", "-t", "push", text], capture_output=True, text=True, timeout=60)
    if r.returncode:
        sys.exit(f"hermes send to push failed: {r.stderr or r.stdout}")


def profile_model(profile):
    """A Profile's model. Only for default's scripts: the other Profiles live under its home."""
    home = HOME if profile == "default" else HOME / "profiles" / profile
    # A regex, so a stuck-card notice can't fail on what the job's Python has installed.
    m = re.search(r'^model:\s*(?:#.*\s*)*(?:default:\s*)?"?([\w./-]+)', (home / "config.yaml").read_text(), re.M)
    return m.group(1) if m else "unknown model"
