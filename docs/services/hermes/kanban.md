---
covers:
  - ansible/services/data/hermes/quota-alerts.py
---
# The Kanban team

Hermes's [Kanban board](https://hermes-agent.nousresearch.com/docs/user-guide/features/kanban) lets several Profiles work on one goal. A **card** is one task on the board, assigned to one Profile, with a status and a result. Cards live in `/opt/data/kanban.db`. The team is four Profiles: orchestrator, researcher, writer and reviewer ([profiles.md](profiles.md)).

## How a goal becomes cards

1. In Hermes Mobile, open a new chat with default (titled Steward in the app) and send `Use kanban_create with triage on to start this as a Kanban goal, and do nothing else: <goal>`. default's `kanban_create` creates the root card and makes the chat the goal's: its notices come back there ([Following a goal in the app](#following-a-goal-in-the-app)). The `/kanban create` slash command doesn't work there: app chats run only `/kanban`'s read verbs (`list`, `show`, `stats` and the like), and the app answers "This Hermes gateway doesn't support that action".
2. Triage splits the goal into child cards with dependencies: research first, then writing, then review. One model call does this, the auto-decomposer, on glm-5.3-flash ([why not deepseek-v4.1-flash](#why-the-decomposer-runs-on-glm)).
3. After the split, the **orchestrator** owns the root card (`kanban.orchestrator_profile: orchestrator`). It routes each child to a Profile by its description. A child that names no existing Profile goes to researcher (`kanban.default_assignee`).
4. The gateway's dispatcher starts a worker for each card that is ready, two at a time (`kanban.max_in_progress`: [safety.md](safety.md#resource-limits)). The worker runs as its Profile, does the job and hands in its full notes or deliverable as a markdown file listed in `kanban_complete`'s `artifacts`, which the card keeps as an attachment ([Following a goal in the app](#following-a-goal-in-the-app)). Research notes and deliverables are written to the goal's folder in the vault, so they outlive the board ([vault.md](vault.md#what-the-kanban-team-writes)). The card's `result` field goes unused: it reaches neither the app nor the next worker. A child card's context carries each done parent's summary and `metadata`, each cut short. A card's scratch workspace is deleted when it completes, but Hermes first copies declared artifacts into the card's attachments.
5. Workers never create cards. Follow-ups go in their summary, and the orchestrator plans them.
6. When every child is done, the orchestrator writes a short summary on the root card (what was delivered, what is uncertain, what is left) and closes it.

### Why the decomposer runs on GLM

The decomposer asks its model for JSON with an `assignee` and `parents` (the cards it waits for) on every card. On `auto` it ran on deepseek-v4.1-flash, and two goals in December 2026 came out with every card on researcher and no dependencies, so writing and review didn't wait for the research.

Hermes keeps no copy of the replies, but replaying the call on past goals shows the fault: the model writes a long body for each card and then often leaves both keys out. Hermes accepts that without an error: a card with no assignee goes to `kanban.default_assignee`, and one with no `parents` starts at once. deepseek-v4.1-flash got 3 of 6 replays wrong (two without the keys, one broken JSON), one of them at high reasoning effort. glm-5.3-flash got 6 of 6 right and deepseek-v4-pro 3 of 3, and GLM is the cheaper of those two.

The likely trigger is a model update: OpenCode Go now serves deepseek-v4.1-flash's 14 December update under the same name, and goals split well until the end of November. Hermes's prompt and parsing didn't change in between. The two versions of the model weren't compared.

To check a split, run `hermes kanban show <card>` on the writing card: its assignee is writer and it lists the research cards as parents. The decomposer's call is in neither Langfuse nor `hermes insights`. Its model is in `/opt/data/logs/agent.log`, on the line `Auxiliary kanban_decomposer: using`.

## The review loop

The reviewer reads the card's acceptance criteria, the writer's output and the researcher's sources. It returns PASS, FAIL or BLOCKED, with a punch-list, and never edits the work.

On FAIL, the orchestrator adds two chained cards: a writer fix, then a reviewer recheck. It links the recheck to the root card as a parent, then blocks the root with kind `dependency`, so the root resumes by itself when the recheck is done. The order matters: Hermes turns a `dependency` block on a card with no unfinished parent into `needs_input`, and the goal then waits for you. After two failed rechecks on one deliverable it adds no more: it blocks the root card with kind `needs_input`, giving the latest punch-list and asking the user what to do. Without that cap, one goal looped through three more drafts and spent about $13 in three hours. A blocked card is unblocked only once its cause is fixed, since a card that is still broken just fails again.

`kanban.review_dispatch` is `false`. When true, Hermes runs its own review step on finished cards. Off, the reviewer is an ordinary card and review stays a manual gate.

Review is the costly part of a goal: the reviewer reads everything the others wrote, and re-reads it on every call. So it spot-checks about 5 citations rather than all of them, within a turn cap ([profiles.md](profiles.md)).

## Following a goal in the app

`kanban_create` subscribes the chat it runs in to the goal's cards, with delivery mode `notify+wake`. Cards copy their parent's and creator's subscriptions, so cards the orchestrator adds mid-run report to the same chat. In an app chat a plain notice shows nothing, and the wake does the work. On each card event (done, blocked, gave up, sent for review), Hermes:

1. adds a notice line to the chat, with the card's title and the first line of its summary, cut at 200 characters;
2. wakes default in that chat for one turn. Its SOUL.md makes that turn a short status report, and on the goal's own completion a post of the deliverable, read from the vault. It never creates, unblocks or completes cards in reply to a notice. It can when you ask: default's app chats have the kanban tools, through the `platform_toolsets.cli` list Hermes keeps in its `config.yaml`, and default looks them up with `tool_search` when it needs them ([profiles.md](profiles.md#trimmed-tools-and-skills)).
3. pushes default's reply to the phone through the connector ([mobile.md](mobile.md)).

So a goal costs one default turn on deepseek-v4.1-flash per card event, about 5 to 10, besides the team's own work. A card created from the CLI subscribes no chat, so nothing reports on it: start goals from the app.

A notice shows only the first line of a summary, so each worker's SOUL.md tells it to write its full output to a markdown file and list it in `kanban_complete`'s `artifacts`. Without that, the researcher once put its whole deliverable in `metadata`, and the notice got a cut-short line. The writer's deliverable and the reviewer's report each end with a `Not checked:` line naming what nobody verified.

Start each goal in a new chat: the chat is how the quota alerts' review count tells goals apart.

Confusing part: the app warns that the Kanban Profiles have no connector. They don't need one: every notice reaches the phone as default's reply.

## Quota alerts

The `quota-alerts` cron job ([profiles.md](profiles.md#cron-jobs)) runs [`quota-alerts.py`](../../../ansible/services/data/hermes/quota-alerts.py) every 15 minutes. It posts three kinds of notice:

| Notice | When | Where |
|---|---|---|
| Stuck card | A `ready` or `running` card's last 3 finished runs were all rate-limited. Says the Profile, model, how long, the reset time from its worker log, and how to switch model | A push to the app |
| Review round | A goal with an open card reaches its third reviewer card, and again on each later one | A push to the app |
| Spend spike | OpenCode Go spend, as Langfuse prices it, over the last 60 minutes passes the limit in the script (`SPEND_LIMIT`). Traces from other tools in the same Langfuse project don't count | A push to the app |

A stuck card needs this because Hermes requeues a rate-limited run without counting a failure: the card never blocks, no notice is sent, and it holds a Kanban slot. A stuck card or a spike alerts once per spell, and alerts again only after a normal run, or once spend drops back under the limit. State is in `/opt/data/scripts/quota-alerts.seen.json`.

The job runs with `--no-agent` and posts through `hermes send`, so it makes no model call, even when a notice goes out, and still works when the limit has hit every model. A crash in the script pushes its error too. The script reads `kanban.db` and the Langfuse keys in `/opt/data/.env` directly. The push target comes from the app's pairing ([mobile.md](mobile.md)), so it needs no key.

Confusing part: the review count groups cards by the app chat that started their goal, so two goals started in one chat count as one, and the spend figure inherits Langfuse's off-peak prices ([profiles.md](profiles.md#models-and-costs)).

The [morning brief](profiles.md#cron-jobs) covers what these alerts don't: each day it names every blocked card, and every card that hasn't moved for over a day.

## What a Deploy does to running cards

A Deploy recreates the container, which kills every running worker. What happens next depends on the container's hostname:

- Each card's claim records the hostname of the worker that took it, and the dispatcher reclaims dead workers only for its own hostname.
- Docker's default hostname is the container ID, which changes on every recreate. So after a Deploy, the new dispatcher saw the old claims as another host's and left the cards until their 15-minute claim expired.
- `hostname: hermes` in `hermes.yaml` keeps the name fixed. The dispatcher sees the dead claims as its own and requeues those cards on its next tick.

A requeued card reruns from the start, with no manual step, and the kill counts as a failure toward the card's retry limit. So before a Deploy, check for running cards first ([running.md](running.md)).
