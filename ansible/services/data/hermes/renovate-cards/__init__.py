"""/renovate: merge the Renovate PRs ops reviewed, from Hermes Mobile (docs/services/hermes/safety.md#merging-from-the-app).

The Deploy ships this dir into ops. The renovate-reviews job's answer goes to the Inbox as written;
this plugin keeps each mergeable PR's verdict next to its reviewed commit, and /renovate offers
those PRs as choices in the app. No model runs between a pick and the merge, and the PR and its
reviewed commit come from the job's pre-check, never from the answer.
"""

import http.client
import json
import logging
import pathlib
import re
import time
import urllib.request

REPO = "subbeh/home-ops"
JOB = "renovate-reviews"
# The reviewed PRs /renovate can merge, with their commits: kept by the job's pre-check.
REVIEWED = pathlib.Path("/opt/data/profiles/ops/scripts/renovate-reviews.cards.json")
PR_LINK = re.compile(rf"\]\(https://github\.com/{REPO}/pull/(\d+)\)")
# A review block starts at a line that links its PR and isn't a bullet or a quote.
BLOCK_START = re.compile(rf"^(?=[^-\s>].*\]\(https://github\.com/{REPO}/pull/\d+\)|\W*Not checked:)", re.MULTILINE)
# What merge-renovate.yaml says last; its own source, printed earlier in the log, has no ##[ marks.
OUTCOME = re.compile(r"##\[(?:notice|warning)\]((?:Merged|Refused).*)")
# Seconds between looks at a merge run, and how many looks.
POLL = 3
POLLS = 120

logger = logging.getLogger(__name__)
# PRs with a merge under way: a second pick of one starts nothing.
merging = set()


def request(url, token, body=None):
    headers = {"Content-Type": "application/json", "User-Agent": f"{REPO} renovate-cards"}
    req = urllib.request.Request(url, json.dumps(body).encode() if body else None, headers)
    # Unredirected: GitHub's log endpoint redirects to blob storage, which must not get the token.
    req.add_unredirected_header("Authorization", token)
    with urllib.request.urlopen(req, timeout=15) as resp:
        return resp.read().decode("utf-8", "replace")


def split_review(text):
    """The review's blocks by PR number, and everything that isn't one PR's only block."""
    blocks, rest = {}, []
    parts = BLOCK_START.split(text)
    numbers = [m.group(1) if (m := PR_LINK.search(part.split("\n", 1)[0])) else None for part in parts]
    for number, part in zip(numbers, parts):
        # Two blocks for one PR: release notes could have faked one, so neither is kept.
        if number and numbers.count(number) == 1:
            blocks[number] = part.strip()
        else:
            rest.append(part)
    return blocks, rest


def pending():
    return json.loads(REVIEWED.read_text()) if REVIEWED.exists() else {}


def save(prs):
    REVIEWED.write_text(json.dumps(prs))


def keep_verdicts(text):
    """Stores each reviewed PR's verdict next to its commit; the review itself goes out unchanged."""
    blocks, _ = split_review(text)
    prs = pending()
    for number, pr in prs.items():
        if number in blocks:
            pr["verdict"] = blocks[number]
    save(prs)


def mark(pr):
    first = pr.get("verdict", "").split("\n", 1)[0]
    return "⚠️" if "⚠️" in first else "✅" if "✅" in first else "no verdict"


def merge(number, head):
    """Runs merge-renovate.yaml for the PR and returns its last word."""
    from agent.secret_scope import build_profile_secret_scope
    from hermes_constants import get_hermes_home

    token = f"Bearer {build_profile_secret_scope(get_hermes_home())['GITHUB_ACTIONS_TOKEN']}"
    api = f"https://api.github.com/repos/{REPO}/actions"
    run = json.loads(request(f"{api}/workflows/merge-renovate.yaml/dispatches", token,
                             {"ref": "main", "inputs": {"pr": number, "head": head}, "return_run_details": True}))
    for _ in range(POLLS):
        time.sleep(POLL)
        try:
            status = json.loads(request(f"{api}/runs/{run['workflow_run_id']}", token))
            if status["status"] != "completed":
                continue
            if status["conclusion"] != "success":
                return f"The merge failed, see {run['html_url']}"
            job = json.loads(request(f"{api}/runs/{run['workflow_run_id']}/jobs", token))["jobs"][0]
            if found := OUTCOME.findall(request(f"{api}/jobs/{job['id']}/logs", token)):
                return found[-1].strip()
        except (OSError, http.client.HTTPException):  # a cut response is no OSError
            # The run goes on without us, so an unanswered look says nothing about the merge.
            logger.warning("Can't read merge run %s", run["html_url"], exc_info=True)
    return f"No result yet, see {run['html_url']}"


def renovate(ctx, platform):
    # A messaging chat is refused, whoever wrote in it. Local is the Webapp, and also a `hermes chat` on the
    # gateway, which any Profile's terminal can start: no worse than the token that terminal already reads.
    if platform != "local":
        return "/renovate works only in Hermes Mobile."
    prs = pending()
    if not prs:
        return "No reviewed Renovate PR waits for a merge."
    number = ctx.ask_choice("Which PR?", [{"value": n, "label": f"#{n} {pr['title']}", "description": mark(pr)}
                                          for n, pr in prs.items()])
    if number is None:
        return "Nothing merged."
    pr = prs[number]
    verdict = pr.get("verdict", "The verdict is in the review.")
    # The buttons name the PR: a repeated /renovate can offer another PR in the same place.
    action = ctx.ask_choice(f"#{number} {pr['title']}\n{pr['url']}\n\n{verdict}"[:3000],
                            [{"value": "merge", "label": f"Merge #{number}", "description": pr["title"][:80]},
                             {"value": "skip", "label": f"Skip #{number}"}, {"value": "cancel", "label": "Cancel"}])
    if action == "skip":
        save({n: p for n, p in pending().items() if n != number})
        return f"Skipped #{number} until a new version comes out."
    if action != "merge":
        return "Nothing merged."
    if number in merging:
        return f"#{number} is being merged already."
    merging.add(number)
    message = ctx.post_message(f"Merging #{number}…")
    try:
        outcome = merge(number, pr["head"])
    except Exception as e:
        logger.exception("Merging PR %s failed", number)
        outcome = f"The merge failed: {e}"
    finally:
        merging.discard(number)
    # Anything but a merge keeps the PR listed, so it can be tried again.
    if outcome.startswith("Merged"):
        save({n: p for n, p in pending().items() if n != number})
    reply = f"{'✅' if outcome.startswith('Merged') else '⚠️'} #{number}: {outcome}"
    # In the chat, not only the reply: the app drops a reply that comes back after its connection did.
    if message.ok:
        message.edit(reply)
        return None
    return reply


def register(ctx):
    def on_review(response_text, **kwargs):
        run = ctx.current_cron_execution()
        if run and run.job_name == JOB:
            keep_verdicts(response_text)

    # Sync: ask_choice blocks for the answer, which only a handler off the event loop may do.
    def command(raw_args, platform=""):
        return renovate(ctx, platform)

    ctx.register_hook("transform_llm_output", on_review)
    ctx.register_command("renovate", command, description="Merge a Renovate PR ops reviewed")
