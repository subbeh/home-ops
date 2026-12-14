"""The morning-brief skill's self-hosting news (docs/services/hermes/profiles.md#cron-jobs).

Prints the last day's stable GitHub releases, with their notes, of the Services assigned to a Host.
The list comes from the public home-ops repo's main branch on every run, so it follows the
inventory without a Deploy. It reads GitHub's GraphQL API with default's read-only
GITHUB_ACTIONS_TOKEN. It always exits 0 and says when GitHub can't be read, so the brief still posts.
weekly-releases.py imports its functions for the weekly rundown.
"""

import json
import re
import textwrap
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

API = "https://api.github.com/graphql"
DATA = Path(__file__).resolve().parent.parent
REPO = ("subbeh", "home-ops")
# Images whose path isn't their app's GitHub repo; None when the app has no releases on GitHub.
UPSTREAM = {
    "copyparty/ac": "9001/copyparty",
    "duartesantos8/opengym-api": "DuarteSantos8/openGym",
    "home-operations/prowlarr": "Prowlarr/Prowlarr",
    "home-operations/qbittorrent": "qbittorrent/qBittorrent",
    "home-operations/sabnzbd": "sabnzbd/sabnzbd",
    "linuxserver/unifi-network-application": None,
    "mazzolino/restic": "restic/restic",
    "tmmrtn/mousehole": "t-mart/mousehole",
    "traefik": "traefik/traefik",
}
FILES = (
    '{ repository(owner: "%s", name: "%s") { inventory: object(expression: "main:ansible/inventory.yml") { ... on Blob { text } }'
    ' vars: object(expression: "main:ansible/group_vars/all/services.yaml") { ... on Blob { text } }'
    ' services: object(expression: "main:ansible/services") { ... on Tree { entries { name object { ... on Blob { text } } } } } } }'
) % REPO
RELEASES = "releases(first: 20, orderBy: {field: CREATED_AT, direction: DESC}) { nodes { tagName url isDraft isPrerelease publishedAt description } }"
# Long notes would fill the brief's context; the link has the rest.
NOTES_MAX = 4000


def fetch(token, query):
    req = urllib.request.Request(API, data=json.dumps({"query": query}).encode(), headers={"Authorization": f"Bearer {token}", "User-Agent": "hermes-service-releases"})
    with urllib.request.urlopen(req, timeout=60) as resp:
        body = json.load(resp)
    # A repo that doesn't exist, or whose org refuses the token, comes back null; report() names it.
    if not body.get("data"):
        raise RuntimeError(body["errors"][0].get("message"))
    return body["data"]


def flow_lists(key, text):
    # shortcut: the container's Python has no YAML parser, so this reads only one-line lists; a block list raises.
    found = re.findall(rf"^ *{key}:(.*)$", text, re.M)
    lists = [re.fullmatch(r" *\[(.*)\] *(?:#.*)?", v) for v in found]
    if not lists or not all(lists):
        raise ValueError(f"{key} is not a one-line list")
    return [n.strip() for m in lists for n in m[1].split(",") if n.strip()]


def branch(tag):
    m = re.search(r"(\d+)\.(\d+)", tag)
    return (int(m[1]), int(m[2])) if m else ()


def upstreams(repo):
    """{Service: (repo, pinned image tag)} for every assigned, public Service; repo is owner/name, None without GitHub releases, or "" when unknown."""
    private = flow_lists("services_private", repo["vars"]["text"])
    files = {e["name"]: e["object"].get("text") or "" for e in repo["services"]["entries"]}
    out = {}
    for name in dict.fromkeys(flow_lists("services", repo["inventory"]["text"])):
        if name in private:
            continue
        # The first container is the app; the ones after it are helpers, such as a database.
        image = re.search(r"^ *(?:- )?image: *([^\s:@]+):?([^\s@]*)", files.get(f"{name}.yaml", ""), re.M)
        path = re.sub(r"^[^/]*\.[^/]*/", "", image[1]) if image else ""
        out[name] = UPSTREAM.get(path, path if re.fullmatch(r"[\w.-]+/[\w.-]+", path) else ""), image[2] if image else ""
    return out


def releases_query(repos):
    parts = ['r%d: repository(owner: "%s", name: "%s") { %s }' % (i, *r.split("/"), RELEASES) for i, r in enumerate(repos)]
    return "{ " + " ".join(parts) + " }"


def report(services, data, since, when="since yesterday", notes_max=NOTES_MAX):
    """`data` holds one r<i> per mapped Service, in order."""
    mapped = [(s, branch(tag)) for s, (repo, tag) in services.items() if repo]
    unknown = [s for s, (repo, _) in services.items() if repo == ""]
    silent = [s for s, (repo, _) in services.items() if repo is None]
    lines = []
    for i, (name, running) in enumerate(mapped):
        if data[f"r{i}"] is None:
            unknown.append(name)
            continue
        nodes = data[f"r{i}"]["releases"]["nodes"]
        if not nodes:
            silent.append(name)
        # An image can have its own version numbers (restic's does), so the pin counts only when upstream has that branch.
        pinned = running in [branch(r["tagName"]) for r in nodes]
        for r in nodes:
            if r["isDraft"] or r["isPrerelease"] or r["publishedAt"] < since:
                continue
            if pinned and () < branch(r["tagName"]) < running:  # a patch for an older branch than the one running
                continue
            notes = (r["description"] or "").strip()
            if len(notes) > notes_max:
                notes = notes[:notes_max] + "\n[cut, the rest is at the link]"
            lines += [f"- {name} {r['tagName']} {r['url']}", textwrap.indent(notes or "no notes", "  > ", lambda _: True)]
    count = sum(l.startswith("- ") for l in lines)
    out = [f"New releases of your Services {when} ({count}):", *lines] if lines else [f"New releases of your Services {when}: none."]
    if unknown:
        out.append(f"Not checked, no readable GitHub repo: {', '.join(unknown)}. If it's the wrong repo, add the image to UPSTREAM in home-ops' service-releases.py.")
    if silent:
        out.append(f"No releases on GitHub to check: {', '.join(silent)}.")
    return out


def read_token():
    env = dict(l.strip().split("=", 1) for l in (DATA / ".env").read_text().splitlines() if "=" in l and l[0] != "#")
    return env["GITHUB_ACTIONS_TOKEN"].strip('"')


def main():
    try:
        token = read_token()
        services = upstreams(fetch(token, FILES)["repository"])
        # An hour over the day, so a brief that starts late misses nothing; the skill's ledger stops repeats.
        since = (datetime.now(timezone.utc) - timedelta(hours=25)).strftime("%Y-%m-%dT%H:%M:%SZ")
        data = fetch(token, releases_query([r for r, _ in services.values() if r]))
        print("\n".join(report(services, data, since)))
    except Exception as e:  # any failure, a bad token included: the brief posts without releases
        print(f"GitHub unavailable: your Services' releases couldn't be read ({type(e).__name__}).")


if __name__ == "__main__":
    main()
