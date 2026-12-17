"""Pre-check for the ops Profile's renovate-reviews cron job (docs/services/hermes/profiles.md#cron-jobs).

Prints each open Renovate PR that waits for a manual merge and wasn't reviewed at this version yet:
its release notes, its diff and the Service files it changes, for the model to judge without tools.
The last line is the wake gate: {"wakeAgent": false} when there is nothing new. A failure makes
Hermes post the error. It also keeps which reviewed PRs the renovate-cards plugin offers for a merge.
"""

import base64
import importlib
import json
import re
from pathlib import Path

# Lives next to this script; its name isn't importable with an import statement.
failures = importlib.import_module("actions-failures")

# Renovate's own line in the PR body, so .renovate/autoMerge.json5's rules aren't repeated here.
MANUAL = "🚦 **Automerge**: Disabled"
# Per PR, after the links are stripped.
NOTES_MAX = 30000
# PR number: the versions reviewed, next to this script in the Profile's scripts dir.
SEEN = Path(__file__).with_suffix(".seen.json")
# PR number: title, link and reviewed commit, offered by the renovate-cards plugin, which adds the verdict.
CARDS = Path(__file__).with_suffix(".cards.json")
# What .github/workflows/merge-renovate.yaml merges; the rest isn't offered, since its merge would always be refused.
MERGEABLE = re.compile(r"ansible/services/(?!(?:semaphore|hermes)\.yaml)[^/]+\.yaml")


def versions(body):
    """The PR's update table without digests: a rebuilt tag moves those, which is no new version."""
    return re.sub(r"`[0-9a-f]{7}`", "", body.split("\n---")[0])


def manual_prs():
    prs = json.loads(failures.get("/pulls?state=open&per_page=100"))
    # Anyone can open a PR on a public repo; only the app itself has this login.
    return [p for p in prs if p["user"]["login"] == "renovate[bot]" and MANUAL in (p["body"] or "")]


def notes(body):
    """The PR body up to Renovate's own footer, without link targets, which are most of its length."""
    text = re.sub(r"\]\(https?://[^)\s]*\)", "]", body.rsplit("\n### Configuration", 1)[0])
    return text if len(text) <= NOTES_MAX else text[:NOTES_MAX] + "\n[cut, the rest is in the PR]"


def report(pr):
    """Prints the PR; true when the merge workflow takes it."""
    print(f"# PR {pr['number']}: {pr['title']}\n{pr['html_url']}\n\n{notes(pr['body'])}\n")
    files = json.loads(failures.get(f"/pulls/{pr['number']}/files?per_page=100"))
    for file in files:
        path = file["filename"]
        print(f"## Diff of {path}\n{file.get('patch', '(no diff)')}\n")
        if path.startswith("ansible/services/"):
            text = base64.b64decode(json.loads(failures.get(f"/contents/{path}?ref=main"))["content"]).decode()
            print(f"## {path} on main\n{text}\n")
    return all(MERGEABLE.fullmatch(file["filename"]) for file in files)


def main():
    seen = json.loads(SEEN.read_text()) if SEEN.exists() else {}
    prs = {str(p["number"]): p for p in manual_prs()}
    current = {n: versions(p["body"]) for n, p in prs.items()}
    new = [n for n in prs if seen.get(n) != current[n]]
    # Earlier reviews stay offered until the PR closes or gets a new version; Skip and a merge drop them.
    cards = {n: c for n, c in (json.loads(CARDS.read_text()) if CARDS.exists() else {}).items() if n in prs and n not in new}
    for n in new:
        if report(prs[n]):
            cards[n] = {"title": prs[n]["title"], "url": prs[n]["html_url"], "head": prs[n]["head"]["sha"]}
    CARDS.write_text(json.dumps(cards))
    # shortcut: a model call that fails after this loses its PRs' review, delete the seen file to redo all open ones.
    SEEN.write_text(json.dumps(current))
    print(json.dumps({"wakeAgent": bool(new)}))


if __name__ == "__main__":
    main()
