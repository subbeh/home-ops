"""Merge and Skip cards for the Renovate PRs ops reviewed (docs/services/hermes/safety.md#the-merge-cards).

The Deploy copies this dir into two Profiles. In ops it turns the renovate-reviews job's answer into
one card per PR. In default, which owns the Discord bot, it handles the buttons. No model runs
between a click and the merge, and the PR and its reviewed commit travel in the button itself, so a
card needs no state and still works after a restart.
"""

import asyncio
import json
import logging
import pathlib
import re
import time
import urllib.request

REPO = "subbeh/home-ops"
JOB = "renovate-reviews"
# #ops, where the job posts.
CARDS_URL = "https://discord.com/api/v10/channels/1567034921732808805/messages"
# The reviewed PRs a card can merge, with their commits: written by the job's pre-check.
REVIEWED = pathlib.Path("/opt/data/profiles/ops/scripts/renovate-reviews.cards.json")
BUTTON = re.compile(r"renovate:(merge|skip):(\d+):([0-9a-f]{40})")
PR_LINK = re.compile(rf"\]\(https://github\.com/{REPO}/pull/(\d+)\)")
# A review block starts at a line that links its PR and isn't a bullet or a quote.
BLOCK_START = re.compile(rf"^(?=[^-\s>].*\]\(https://github\.com/{REPO}/pull/\d+\)|\W*Not checked:)", re.MULTILINE)
# What merge-renovate.yaml says last; its own source, printed earlier in the log, has no ##[ marks.
OUTCOME = re.compile(r"##\[(?:notice|warning)\]((?:Merged|Refused).*)")
# Seconds between looks at a merge run, and how many looks.
POLL = 3
POLLS = 120

logger = logging.getLogger(__name__)
# PRs with a merge under way: a second click on one starts nothing.
merging = set()


def request(url, token, body=None):
    headers = {"Content-Type": "application/json", "User-Agent": f"DiscordBot (https://github.com/{REPO}, 1.0)"}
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
        # Two blocks for one PR: release notes could have faked one, so neither goes on a card.
        if number and numbers.count(number) == 1:
            blocks[number] = part.strip()
        else:
            rest.append(part)
    return blocks, rest


def card(number, pr, verdict):
    buttons = [{"type": 2, "style": style, "label": label, "custom_id": f"renovate:{label.lower()}:{number}:{pr['head']}"}
               for label, style in (("Merge", 3), ("Skip", 2))]
    return {"embeds": [{"title": f"#{number} {pr['title']}"[:256], "url": pr["url"], "description": verdict[:4096]}],
            "components": [{"type": 1, "components": buttons}], "allowed_mentions": {"parse": []}}


def post_cards(text):
    """Posts a card per reviewed PR and returns the rest of the review, which the job then posts."""
    from agent.secret_scope import get_secret

    token = f"Bot {get_secret('HERMES_REVIEW_CARDS_TOKEN')}"
    blocks, rest = split_review(text)
    for number, pr in json.loads(REVIEWED.read_text()).items():
        verdict = blocks.pop(number, None)
        try:
            request(CARDS_URL, token, card(number, pr, verdict or "The verdict is in the review message."))
        except OSError:
            logger.exception("No card for PR %s", number)
            if verdict:
                rest.insert(0, verdict)
        # shortcut: Discord takes 5 messages per 5 seconds and Hermes stops a hook after 30, upgrade past 20 cards a day.
        time.sleep(1)
    return "\n\n".join(part.strip() for part in [*blocks.values(), *rest] if part.strip()) or "[SILENT]"


def merge(number, head):
    """Runs merge-renovate.yaml for the PR and returns its last word."""
    from agent.secret_scope import build_profile_secret_scope
    from hermes_constants import get_hermes_home

    # A click runs outside any turn, so no Profile scope is bound: read the gateway's own Profile.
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
        except OSError:
            # The run goes on without us, so an unanswered look says nothing about the merge.
            logger.warning("Can't read merge run %s", run["html_url"], exc_info=True)
    return f"No result yet, see {run['html_url']}"


async def click(interaction, allowed):
    found = BUTTON.fullmatch((interaction.data or {}).get("custom_id", ""))
    if not found:
        return
    action, number, head = found.groups()
    # Ids only: no wildcard, role or pairing lets anyone else merge.
    if str(interaction.user.id) not in allowed:
        return await interaction.response.send_message("You can't use this card.", ephemeral=True)
    if number in merging:
        return await interaction.response.send_message("This PR is being merged already.", ephemeral=True)
    if action == "skip":
        await interaction.response.defer()
        return await interaction.message.edit(content="Skipped until a new version comes out.", view=None)
    merging.add(number)
    try:
        await interaction.response.defer()
        await interaction.message.edit(content="Merging…")
        outcome = await asyncio.to_thread(merge, number, head)
    except Exception as e:
        logger.exception("Merging PR %s failed", number)
        outcome = f"The merge failed: {e}"
    finally:
        merging.discard(number)
    # Anything but a merge keeps the buttons, so it can be tried again.
    if outcome.startswith("Merged"):
        await interaction.message.edit(content=f"✅ {outcome}", view=None)
    else:
        await interaction.message.edit(content=f"⚠️ {outcome}")


def register(ctx):
    def on_review(response_text, **kwargs):
        run = ctx.current_cron_execution()
        return post_cards(response_text) if run and run.job_name == JOB else None

    def wire(bot, adapter):
        async def on_interaction(interaction):
            # The adapter resolves DISCORD_ALLOWED_USERS to ids when it connects.
            await click(interaction, adapter._allowed_user_ids)

        bot.add_listener(on_interaction)

    ctx.register_hook("transform_llm_output", on_review)
    ctx.register_platform_handler("discord", wire)
