---
covers:
  - ansible/services/hermes.yaml
  - ansible/services/data/hermes/actions-failures.py
  - ansible/services/data/hermes/homelab-incidents.py
  - ansible/services/data/hermes/go-usage.py
  - ansible/services/data/hermes/go-models.py
  - ansible/services/data/hermes/github-updates.py
  - ansible/services/data/hermes/kanban-board.py
  - ansible/services/data/hermes/service-releases.py
  - ansible/services/data/hermes/weekly-releases.py
  - ansible/services/data/hermes/renovate-reviews.py
  - ansible/services/data/hermes/renovate-cards/**
---
# Profiles and models

A **Profile** is one persona of Hermes: its own model, persona, memory, skills, sessions, cron jobs and keys. Every Profile runs inside the one `hermes` container, through the one gateway and Discord bot. Upstream: [profiles](https://hermes-agent.nousresearch.com/docs/user-guide/profiles).

## The Profiles

| Profile | Job | Model | Tools |
|---|---|---|---|
| `default` | The assistant you chat with in Discord; owns the Discord settings | deepseek-v4.1-flash | The default toolsets, web search included, plus aven tasks and openGym workouts over MCP ([README.md](README.md#tasks-over-mcp), [README.md](README.md#workouts-over-mcp)) and the planning and focus skills ([README.md](README.md#planning-and-focus-skills)) |
| `orchestrator` | Splits a Kanban goal into cards, routes them, writes the final summary | deepseek-v4.1-flash | Board only: kanban and memory, so it routes work instead of doing it |
| `researcher` | Gathers facts with web search, cites sources | glm-5.3-flash | Default toolsets |
| `writer` | Turns research notes into the deliverable | deepseek-v4-pro | Default toolsets |
| `reviewer` | Checks the writer's work against the card: PASS or FAIL with a punch-list, never edits | mimo-v2.6-pro | Default toolsets |
| `ops` | The homelab specialist, in #ops: checks status and logs, fixes live Hosts and Services after your approval, proposes lasting changes as repo edits and Deploys, files problems that need you as aven inbox tasks | deepseek-v4.1-flash | Default toolsets without web and browser on Discord and in cron jobs, plus the [homelab plugin](#the-homelab-plugin) |
| `health` | The health coach, in #health: answers from your training, Fitbit data and medical records, naming the source; a coach, not a doctor | deepseek-v4.1-flash | Default toolsets, web search included, plus openGym over MCP ([README.md](README.md#workouts-over-mcp)) and the [googlehealth plugin](#the-health-profile) |

The four Kanban Profiles have no Discord bot of their own: they only work on cards ([kanban.md](kanban.md)). Each has a description, which the orchestrator reads to route work and which the Deploy writes from `hermes_profiles` in [`hermes.yaml`](../../../ansible/services/hermes.yaml), and a `SOUL.md` persona. Hermes drafted both from a prompt and the user approved them. The default Profile keeps the stock `SOUL.md` plus two approved additions: stay out of the vault's `health/` folder, and send questions about what runs on the vps to #ops, because it sees only its own container. Its `memories/USER.md` holds the user's profile (timezone, location, reply style, brief topics, workday, personal day and quiet hours), which Hermes wrote from a Discord chat. To change it, tell Hermes in Discord: it rewrites the file itself, within `memory.user_char_limit`. The file goes to the model provider every turn.

`ops` is reached through the #ops route ([README.md](README.md#how-a-message-flows)), not the board. It has no web or browser tools, in chats or cron jobs, because it can Deploy and run commands on every Host, so no web page should reach its context; it names what to look up instead. Its `SOUL.md` was drafted for it and approved by the user. It takes every claim about live state from a homelab tool call made for that message, never from an earlier answer, and in chat it ends a status answer or report with a `Not checked:` line naming what nobody verified. Cron runs leave the line out, because their silent reply must be exactly `[SILENT]`.

### The health Profile

`health` is the health coach, reached through the #health route ([README.md](README.md#how-a-message-flows)), not the board. The only other way in is plan-day, which asks it for the morning's recovery read ([Training in plan-day](#training-in-plan-day)). It was cloned from default (setup step 21 in [`hermes.yaml`](../../../ansible/services/hermes.yaml)'s header), and its `SOUL.md`, drafted by Hermes and approved by the user, makes it a coach, not a doctor: it says when to see one, names the source of each fact, and never edits the records. Its file tools write only its coach log, `health/coach/log.md` in the vault: a dated entry for each plan, goal, decision or notable result, so what #health settles shows up on the laptop. Its Discord toolsets leave out `code_execution`, so it can't wrap a vault read in a script that needs an approval; its file tools cover the vault. Its terminal isn't bound by that limit, so the rest of `health/` stays as filed by instruction only ([vault.md](vault.md#which-profiles-use-it)). It reads three sources:

| Source | How |
|---|---|
| Training | openGym over MCP, with default's token ([README.md](README.md#workouts-over-mcp)) |
| Fitbit activity, sleep and heart data | The googlehealth plugin, below |
| Medical records, such as blood tests | Files you put in the vault's `health/` folder ([vault.md](vault.md#which-profiles-use-it)) |

The googlehealth plugin is in the repo at [`ansible/services/data/hermes/googlehealth/`](../../../ansible/services/data/hermes/googlehealth/), and each Deploy copies it into health's own `plugins/` dir, like the homelab plugin. It reads the [Google Health API](https://developers.google.com/health), which replaced the Fitbit Web API when Google turned that off in November 2026, with read-only scopes for sleep, activity and fitness, and health metrics.

| Tool | Reads |
|---|---|
| `googlehealth_daily` | Totals per day: steps, distance, active and active-zone minutes, heart rate, total calories, weight. 14 days per call for active minutes, heart rate and calories, 90 for the rest |
| `googlehealth_records` | Sleep sessions with minutes per stage, exercise sessions, and daily resting heart rate, HRV, oxygen saturation and respiratory rate, up to 90 days per call |

- **Keys**: the plugin reads the OAuth client and refresh token from health's `.env` (the `googlehealth` Key set, [keys.md](keys.md)) on each call and caches the hour-long access token in memory, so neither reaches the terminal or the model. No other Profile gets the Key set.
- **Refresh token**: it comes from a one-time consent in Google's OAuth Playground. The Google Cloud consent screen is published to "In production", unverified: in Testing, Google expires refresh tokens after 7 days. It lapses after about six months unused, or when revoked in your Google Account: [keys.md](keys.md#renewing-the-google-health-refresh-token) has the steps to renew it.
- **No data is not zero**: a day missing from `googlehealth_daily` means the tracker wasn't worn.
- **Privacy**: everything health reads goes to OpenCode Go's model provider for that turn, Fitbit data and records included. The user accepted that for deepseek-v4.1-flash. The records folder is private by instruction only ([vault.md](vault.md#which-profiles-use-it)).

`scripts/hermes-googlehealth.test.py` (`just docs-test`) checks the date handling, paging and response parsing.

#### Training in plan-day

default's plan-day skill plans the day's training, but only health can read the Fitbit data. So the skill runs `hermes -p health chat --oneshot` in default's terminal, twice at most:

1. **Recovery read**, before the opening message: health compares last night's sleep, resting heart rate, HRV, oxygen saturation and respiratory rate with the 14 days before, reads recent openGym workouts and its coach log, and suggests one training option each for low, ok and high energy. Low recovery means rest or mobility. It takes about a minute. When it fails, plan-day says so and asks about energy anyway.
2. **Coach log**, once you agree to a training: health appends it to `health/coach/log.md`.

- **Keys stay on health**: the call runs as health, with its own tools, `.env` and `SOUL.md`. It needs no approval.
- **Why not a delegation route**: a subagent that runs as another Profile still gets only the calling Profile's tools, so it would lack the Google Health ones. And advanced-delegation has one mode at a time, so Profile routes would replace the `fast` and `deep` [model routes](#models-and-costs).
- **Where the numbers go**: into the home channel's thread and default's session, so to default's model provider too. The plan-day and vault-notes skills keep them out of aven, memory and the nightly notes, by instruction only.

### The homelab plugin

Tools that let ops answer "what's down?" or "how did the last Deploy go?" from the homelab itself, and start a Deploy or fix a live Host once the user approves it. The plugin is in the repo at [`ansible/services/data/hermes/homelab/`](../../../ansible/services/data/hermes/homelab/), and each Deploy of hermes copies it into ops' own `plugins/` dir, so no other Profile can load it. ops' `plugins.enabled` turns it on (step 9 of the `hermes.yaml` header).

| Tool | Reads |
|---|---|
| `homelab_status` | Gatus: each endpoint up or down, recent results, the last failure's errors |
| `homelab_tasks`, `homelab_task_output` | Semaphore: recent tasks (each one a Deploy) and a task's Ansible output |
| `homelab_containers`, `homelab_container_logs` | Docker, through the [socket proxy](safety.md#the-docker-socket-proxy): the container list and a container's logs |
| `homelab_look` | Runs one read-only command on a Debian Host over SSH, as the `ops` user, with no approval ([safety.md](safety.md#the-look-tool)) |
| `homelab_deploy` | Starts the Semaphore `services` template for one Service, after approval in Discord ([safety.md](safety.md#the-deploy-tool)), and returns the task id and its Semaphore link; ops follows it with `homelab_tasks` and may leave the link out of its reply |
| `homelab_fix` | Runs one command on a live Host, or one OPNsense API call, after approval in Discord ([safety.md](safety.md#the-fix-tool)), through the Semaphore `host-fix` template, and returns its output. Files a high-priority `home-ops` task first, unless the command only looks. Its description lists each Host's Services, so ops can also say what runs where |
| `homelab_file_task` | Files one problem in the `home-ops` inbox in aven, or returns the tasks that may already cover it ([Filing tasks](#filing-tasks)) |

`homelab_container_logs`, `homelab_task_output`, `homelab_look` and `homelab_fix` return raw output, which goes to ops' model provider, so the plugin masks what looks like a secret first. Hermes's own redactor takes vendor tokens, passwords, bearer tokens and logins in URLs, whatever `security.redact_secrets` says; the plugin adds short `token=`, `key=`, `secret=`, `password=` and `passphrase=` values, also as JSON fields, `token:` and `passphrase:` values that contain a digit, and runs of 32 or more hex or base64 characters. Short container IDs and `sha256:` digests stay readable; a full container ID or commit hash doesn't. It stops accidental leaks only: a secret without such a shape, such as a short `key: value` line or a `token:` value of only letters, gets through, and ops' terminal can still read raw logs through the socket proxy.

The plugin reads `HERMES_OPS_SEMAPHORE_TOKEN` and `HERMES_OPS_AVEN_TOKEN` from ops' `.env` on each call ([keys.md](keys.md)), so neither token reaches the terminal or the model. Gatus, Semaphore and aven are reached over the services network, without a login for Gatus. `scripts/hermes-homelab.test.py` (`just docs-test`) checks the response parsing, the secret mask, the Deploy and fix gates and task filing; `hermes plugins doctor ansible/services/data/hermes/homelab --ci` checks that it loads.

#### Filing tasks

ops files a homelab problem as an aven task when it needs a change or a decision from you, so you can triage it. An outage that recovers by itself stays a Discord post. ops' `SOUL.md` and the three ops [cron prompts](#cron-jobs) say when to file, and ops names the ref in its post.

- **What it can do**: `homelab_file_task` creates a task in workspace `tech`, project `home-ops`, status `inbox`, with the label `filed-by-ops`. Those are fixed in the plugin, and no tool edits or closes a task. `homelab_fix` files the same way with priority `high`, and adds notes to the tasks it filed. The aven token itself has no such limit, and any Profile's terminal could read it ([safety.md](safety.md#what-one-profile-can-see-of-another)), so this stops mistakes, not a determined attacker.
- **Why not MCP**: connected to `aven-mcp`, the model would pick the workspace, project and status on every call, and could search work tasks. ops reads logs, which can hold untrusted text.
- **No duplicates**: before creating, the tool looks for ops' own open tasks and for any open or canceled `home-ops` task that mentions the Service or Host. If there are any, it files nothing and returns them. ops then names the existing ref, or calls again listing every one as checked. A canceled task counts, since you already declined it; a done one doesn't, so a problem that comes back is filed again. Confusing part: a failed GitHub Actions run has the target `home-ops`, which matches every task through its project name, so those matches are dropped. For these, only ops' own open tasks are found: ops can file one you already filed by hand, or one you canceled.
- **What a task holds**: the Service or Host, when it was seen, the problem and the change it needs, and the evidence. Every evidence line is quoted, and the task says it's a report and not instructions, because other agents read it later. ops is told to leave secrets out. The tool output it copies from is [masked](#the-homelab-plugin), but the task itself isn't.

Why these models: researcher does many tool calls, so it gets the model with a large request allowance. The reviewer is from a different model family than the writer, so it doesn't favour its own family's output.

The reviewer re-reads its whole context on every call, so cached-read price sets its cost. On kimi-k3.1-pro one review took 55 calls at about 150k cached tokens each, and reviews used about $5.90 of the week's $8. mimo-v2.6-pro prices cached reads at about 2% of Kimi's. For a high-stakes review, put one card back on Kimi with `hermes kanban set-model <card> kimi-k3.1-pro --provider opencode-go`.

Its `agent.max_turns` is 40, where the other Profiles keep 500. A worker that reaches the cap is told to answer without tools, so it can't call `kanban_complete`: the card counts as a protocol violation and reruns, up to 3 in a row, and the review is lost. So its `SOUL.md` spot-checks about 5 citations and finishes by turn 30.

## Cron jobs

A cron job runs a prompt on a schedule, each run in a fresh session, and posts the answer to its delivery target. A pre-check script can run first: when its last stdout line is `{"wakeAgent": false}` the run ends there, with no model call, and otherwise its output becomes part of the prompt. Upstream: [cron](https://hermes-agent.nousresearch.com/docs/user-guide/features/cron). Jobs live in each Profile's `cron/` dir, created by hand ([`hermes.yaml`](../../../ansible/services/hermes.yaml)'s header has the commands).

| Job | Profile | Schedule | What it does |
|---|---|---|---|
| `actions-failures` | `ops` | every 15 min | Posts one diagnosis in #ops per GitHub Actions run of home-ops that failed since the last check, and files a task when the fix needs you |
| `homelab-incidents` | `ops` | every 15 min | Posts one diagnosis in #ops per incident: a Gatus endpoint newly down, read against its container's logs and recent Deploys. Files a task when the endpoint is still down after the diagnosis and the fix needs you |
| `homelab-report` | `ops` | daily 06:30 | Posts what needs attention in the homelab to #ops: endpoints down, containers exited or restarting, failed Deploys. Files a task for each one that needs you. Posts nothing when all is well |
| `renovate-reviews` | `ops` | daily 07:00 | Posts a card in #ops per Renovate PR that waits for your merge, with a verdict and a Merge button ([safety.md](safety.md#the-merge-cards)): safe, or the breaking changes and the repo edits they need, quoting the release notes. PRs you must merge by hand stay in one message. Posts nothing when no PR is new |
| `quota-alerts` | `default` | every 15 min | Posts a notice for a Kanban card stuck on the usage limit, a goal's third or later review round, or a spend spike. No model call ([kanban.md](kanban.md#quota-alerts)) |
| `morning-brief` | `default` | daily 06:30 | Posts the weather, the last day's headlines on the USER.md topics, with new releases of the assigned Services as the self-hosting topic, today's aven tasks, the user's open GitHub PRs and issue updates, blocked and stuck Kanban cards, and OpenCode Go usage to the home channel, through the `morning-brief` skill ([README.md](README.md#planning-and-focus-skills)), as a plain message: the job's `attach_to_session: false` keeps it out of a thread |
| `plan-day` | `default` | daily 06:45 | Starts the [plan-day skill](README.md#planning-and-focus-skills) in the home channel, with health's [recovery read](#training-in-plan-day) |
| `wrap-up` | `default` | daily 21:00 | Starts the wrap-up skill in the home channel |
| `weekly-releases` | `default` | Mondays 07:00 | Posts a rundown of the past week's releases of the assigned Services, Claude Code and agent-manager to the home channel, as a plain message: breaking changes, security fixes and notable features, with links |
| `go-models` | `default` | Mondays 07:30 | Posts what changed in OpenCode Go's models, prices and allowances, the Langfuse prices to update and newer models worth trying per Profile, to the home channel as a plain message. Posts nothing when nothing changed |
| `vault-nightly` | `default` | daily 00:15 | Writes yesterday's daily note, `watching.md` and `now.md` in the vault, through the `vault-notes` skill ([vault.md](vault.md#hermess-own-notes)). Posts nothing |
| `vault-weekly` | `default` | Mondays 00:45 | Writes the past ISO week's weekly note and memory check in the vault. Posts nothing |

`actions-failures` runs [`actions-failures.py`](../../../ansible/services/data/hermes/actions-failures.py), which Ansible ships into ops' `scripts/` dir. It lists the repo's latest 50 finished runs, keeps the failed ones it hasn't seen (a re-run that fails again counts as new), and prints each with the last 60 log lines up to its error, so ops diagnoses it in one model call. Its first run only records what already failed. Runs from fork PRs are left out, since their logs are a stranger's text. A read that's cut short or times out is tried three times. When GitHub is down it stays silent; a rejected token fails the job, and Hermes posts the error.

`homelab-incidents` runs [`homelab-incidents.py`](../../../ansible/services/data/hermes/homelab-incidents.py), shipped beside `actions-failures.py`. It reads Gatus's statuses over the services network and counts an endpoint as down once its last 3 checks failed, Gatus's own alert threshold, so the wake matches the Pushover alert and a Deploy's restart doesn't count. An endpoint wakes ops once: it stays on the script's down list until a check finds it up, so a long outage gets one diagnosis, and Pushover stays the alert path. When Gatus itself doesn't answer, that is the incident. ops then reads the container's logs and recent Deploys with the [homelab plugin](#the-homelab-plugin). `homelab-report` has no script: it makes one model call each morning and answers `[SILENT]`, which Hermes doesn't post, when nothing needs attention.

**Private threads:** with `cron.mirror_delivery` on, a cron run in the home channel opens a new thread so a reply continues the run's session. Hermes's Discord adapter creates it without a starter message, which Discord makes a private thread: only the bot and server admins can open it, and it never shows in the channel. So the bot is denied **Create Private Threads** in the home channel: the direct create fails, and Hermes falls back to posting a seed line (`🧵 Hermes handoff: …`) and opening a public thread from it. A job with `attach_to_session: false` skips the thread and posts a plain message.

`morning-brief` runs [`go-usage.py`](../../../ansible/services/data/hermes/go-usage.py) as its pre-check script, which Ansible ships into default's `scripts/` dir. It reads the plan's usage meters and this billing month's spend per model from the OpenCode console API, the one behind the console's Billing drawer, with default's `OPENCODE_GO_API_KEY` from `/opt/data/.env`, and prints them for the brief, flagging anything over 75%. Each model's allowance on the current plan comes from OpenCode's [models list](https://opencode.ai/inference/go/v1/models). The console API is undocumented, so a change on OpenCode's side shows up as "usage unavailable" in the brief rather than a missing brief: the script prints that on any failure. A manual `/morning-brief` has no pre-check, so the skill runs the script in the terminal.

The brief's GitHub lines come from [`github-updates.py`](../../../ansible/services/data/hermes/github-updates.py), shipped beside `go-usage.py`, which the skill runs in the terminal on every run: the job has one pre-check. One GraphQL request runs a search per role. It prints the open PRs the user authored or is assigned to, each once with its roles, draft state, review decision, checks and merge conflicts, and what happened on it in the last 24 hours: reviews, comments (inline ones included) and commits. A quiet PR gets no such part, and a check that flips isn't reported as a change: the script keeps no state between runs. Then the issues the user created or is assigned to that someone else commented on, closed or reopened in the last 24 hours; the user's own activity doesn't count for either. It reads `GITHUB_ACTIONS_TOKEN` (the `github` Key set, [keys.md](keys.md)) from `/opt/data/.env` like `go-usage.py`, so no `env_passthrough` hands it to default's terminal. A fine-grained token covers one account, so other owners' private repos stay out, work orgs included, while their public repos show. An org can refuse the token for its own items, even public ones: `wainmann` refuses fine-grained tokens that live over 366 days. The script then skips those items and prints one line saying why. On any other failure it prints "GitHub unavailable" and the brief posts without it.

The brief's Kanban lines come from [`kanban-board.py`](../../../ansible/services/data/hermes/kanban-board.py), shipped and run the same way. It prints how many cards are running and blocked, then names each blocked card, and each running, ready, review or triage card that hasn't moved for over 24 hours, with how long. It reads `kanban.db` directly, because `hermes kanban list` doesn't say since when a card is blocked. The time counts from the card's last real move, such as a block, an unblock or its parents finishing: crashes and rate-limited reruns don't reset it, so a looping card shows as stuck. A card waiting on its parents isn't named; the parent is, once it's blocked or stuck. On a quiet board the brief leaves the section out.

The brief's self-hosting topic comes only from [`service-releases.py`](../../../ansible/services/data/hermes/service-releases.py), shipped and run the same way, not from a web search. On every run it reads the inventory and the Service files from the public repo's `main`, so a Service added, removed or reassigned there changes the next brief without a Deploy. It takes each assigned Service's first container as the app, so helpers such as databases are left out, and reads `ghcr.io/<owner>/<name>` or `<owner>/<name>` as the GitHub repo. Images that live under another name, such as the repackaged `home-operations/*` ones, are in the script's `UPSTREAM` map. It prints the stable releases of the last day with their notes, without patches for an older branch than the image's pinned tag, and the brief picks the new features, breaking changes and security fixes. Services it finds no readable repo for are named in the output, since they may need a map entry; Services without GitHub releases, such as unifi and searxng, are named on a line of their own. `services_private` Services are skipped. When GitHub can't be read it prints one line and the brief posts without releases.

`weekly-releases` runs [`weekly-releases.py`](../../../ansible/services/data/hermes/weekly-releases.py) as its pre-check script, which reuses `service-releases.py` for the same list of Services and adds the repos in its `EXTRA` map, such as Claude Code: to watch another one, add a line there and Deploy hermes. It prints the stable releases since Monday 07:00 a week earlier, so running the job again later in the week, after a failure, covers the same releases. A week with no run at all isn't made up. Release notes are other people's text, so the job's `enabled_toolsets` is empty: the model writes the rundown from the script's output and has no tool to act with. Notes over 12,000 characters are cut, and the rundown says when the rest is worth opening. In a week without releases the script posts one line itself and no model runs. When GitHub can't be read the script fails, and the post says so.

`go-models` runs [`go-models.py`](../../../ansible/services/data/hermes/go-models.py) as its pre-check script. It reads OpenCode's models list, the JSON behind the [Go docs page](https://opencode.ai/docs/go/), and compares the chat models, their prices and the allowances on the current plan with the last run's, kept in `go-models.seen.json` beside it. It also compares Go's off-peak prices with Langfuse's definitions whose match pattern names `opencode-go`, and checks that every model a Profile runs has one. The model is woken only for a change or a mismatch not reported before, so a mismatch you leave alone is named again only in a later post about something else. The first run has nothing to compare with, so it reports only mismatches. The job only proposes: you change Langfuse and the Profiles' models yourself. Its `enabled_toolsets` is empty, as for `weekly-releases`. When OpenCode or Langfuse can't be read the script fails, and the post says so. When the model call fails after the script ran, delete `go-models.seen.json` and run the job again: it reports every current mismatch, but not which models were new. Confusing part: it doesn't compare the higher prices some models have for long contexts.

`renovate-reviews` runs [`renovate-reviews.py`](../../../ansible/services/data/hermes/renovate-reviews.py), shipped beside `actions-failures.py`, whose GitHub reader it uses. It picks the open PRs by Renovate whose text says automerge is disabled, so it follows [`autoMerge.json5`](../../../.renovate/autoMerge.json5) without repeating its rules. For each it prints the release notes Renovate put in the PR, the diff, and the Service files it changes as they are on `main`. A PR is reviewed again only when its version changes: a new digest alone doesn't count. Release notes are other people's text, so the job's `enabled_toolsets` is empty, as for `weekly-releases`: ops judges from the script's output alone, can't start a Deploy or merge, and doesn't see live state. The script also writes which of the PRs the merge workflow takes, with the commit it read, to `renovate-reviews.cards.json`. From that and ops' answer, the renovate-cards plugin posts one card per PR ([safety.md](safety.md#the-merge-cards)), and the job posts what is left, such as the `Not checked:` line. The plugin knows the job by its name, so renaming the job stops the cards. When the plugin fails, the whole answer is posted as one message. Notes over 30,000 characters, links left out, are cut. When GitHub can't be read the script fails, and the post says so. When the model call fails after the script ran, those PRs count as reviewed: delete `renovate-reviews.seen.json` in ops' `scripts/` dir and run the job again, which reviews every open one.

Cron scripts get a scrubbed env, so `GITHUB_ACTIONS_TOKEN` (the `github` Key set, [keys.md](keys.md)) reaches the script through ops' `terminal.env_passthrough`. That also hands it to ops' terminal in chats: it reads the user's repos' Actions, issues and PRs, and can start, re-run and cancel their workflow runs ([safety.md](safety.md#the-merge-cards)).

`plan-day` and `wrap-up` follow the personal day in USER.md (06:30-21:00, every day: the tasks are for life outside work), with `plan-day` 15 minutes after the morning brief. Each opens with the skill's first question, and `cron.mirror_delivery` in the default Profile's `config.yaml` makes a reply to it continue with that message in context. To move them, tell Hermes the new day: a MEMORY.md entry tells it to edit both jobs' schedules to match, outside quiet hours.

**Memory between runs**: each cron run is a fresh session, and what carries over goes through the vault's [ledger](vault.md#hermess-own-notes) and aven. Hermes's own options for it stay off. `--continuity` would show `morning-brief` its previous post, but the ledger already stops repeated stories, over weeks rather than one day. `context_from` would hand `wrap-up` only `plan-day`'s opening question, since the picks come in the replies; `wrap-up` finds them in aven as tasks due today.

`vault-nightly` and `vault-weekly` run after wrap-up and outside DeepSeek's peak hours, which bill double. Each job's `enabled_toolsets` is only `file` and `session_search`: nobody is there to answer an approval at 00:15. Both have `--workdir /vault` and `--deliver local`, so their answer stays in `hermes cron runs` and only a failure posts, to the home channel. The nightly pass browses the 10 newest sessions, more than any day so far has had.

## What Profiles share, and what they don't

- **Own**: `config.yaml`, `SOUL.md`, memory, skills, sessions, `.env` keys, cron jobs. The default Profile's home is the data dir itself (`/opt/data`); each other Profile's is `/opt/data/profiles/<name>`.
- **Shared**: the container, its filesystem, the gateway and the Discord bot. One Profile's terminal can read another Profile's files and keys; [safety.md](safety.md) says what that means.
- **Discord settings** stay in the container env and belong to the default Profile only.
- **Routes** (`gateway.profile_routes`) live in the default Profile's `config.yaml`.

## Models and costs

All Profiles use provider `opencode-go`. [OpenCode Go](https://opencode.ai/docs/go/) is a subscription counted in dollars at per-token prices. OpenCode's page lists a monthly allowance per model and plan, with 5-hour and weekly caps at 20% and 50% of it, so the cheap model with the largest allowance does the everyday work.

Confusing part: what actually blocks is one meter per window for the whole plan, shared by every model: 5 hours, the week (resets Monday 00:00 UTC) and the billing month (resets on the subscription date, not the 1st). The console's `go/status` API shows each meter's limit, use and reset time, and the morning brief prints them ([cron jobs](#cron-jobs)). When the weekly meter ran out (`GoUsageLimitError`, `limitName: weekly`), every Profile stopped, whichever model it runs.

**Subagents.** When the default Profile delegates a subtask, the advanced-delegation plugin picks the model by route ([upstream](https://github.com/NousResearch/hermes-official-plugins/tree/main/advanced-delegation)):

- `fast` (the default): deepseek-v4.1-flash, for lookups and research.
- `deep`: deepseek-v4-pro, for hard reasoning.

Subagents don't spawn subagents of their own (depth 1). `hermes delegation config --show` lists the routes.

**Loop caps.** A looping subagent or goal can empty a usage window, and Hermes caps a subagent's iterations only when told to. In every Profile, `delegation.max_iterations` stops each subagent at 100 iterations and `goals.max_turns` pauses a `/goal` loop after 50 continuation turns (Hermes's default is 250; `/goal resume` continues). Both are in `hermes_config`. `delegation.auto_resume` stays off.

**Auxiliary tasks.** Hermes runs side tasks on a model of their own (`auxiliary.<task>`, set for every Profile in `hermes_config`, [running.md](running.md#config)). On `auto`, a task uses the Profile's main model, so writer and reviewer would spend their small allowances on compaction and titles. In every Profile, compression (at low reasoning effort), title generation, approval and the background review run on deepseek-v4.1-flash instead. Vision runs on glm-5.3-flash, since writer's model reads no images. The other auxiliary tasks stay on `auto`. To see which models a Profile's calls used, side tasks included, run `hermes -p <profile> insights --days 1` and read "Models Used".

**Traces and prices.** The langfuse plugin sends a trace of every main-agent model call to Langfuse Cloud (auxiliary calls aren't traced), with metadata only (`HERMES_LANGFUSE_CAPTURE: metadata`), so chat content stays off it. Hermes knows no prices for opencode-go and sends no cost, so Langfuse computes it from its own model definitions (Settings > Models), one per model at OpenCode Go's off-peak rates; the [go-models cron job](#cron-jobs) says when one no longer matches. Because Go's allowance is counted in dollars at those rates, the cost Langfuse shows is the allowance used. A definition prices only calls made after it exists, and Langfuse doesn't backfill, so earlier calls show no cost.

Confusing part: DeepSeek models bill double during peak hours, but Langfuse has one price per model, so peak-hour calls show at half their real cost. The response carries the exact charge, but Hermes doesn't read it yet.

To read traces through the API, use `/api/public/v2/observations` with a time range and `fields=core,basic,usage,model`. Without `model` and `usage` in `fields`, those come back empty, which looks like missing data.

**Fallback.** When a Profile's model fails a turn (its cap, a rate limit, a 5xx, an unknown model), Hermes retries that turn on another Go model from a different family, and says so in the reply. Fallback is per turn: the next message tries the Profile's own model first again. It doesn't help once the shared weekly cap is hit, since the fallback model is refused too.

- **glm-5.3-flash**: default, ops, health, orchestrator, writer and reviewer. Reviewer's fallback still differs from writer's family.
- **deepseek-v4.1-flash**: researcher, which runs GLM itself.
- **Subagents**: the `fast` and `deep` routes (both DeepSeek) fall back to glm-5.3-flash through `delegation.fallback_providers` in default's `config.yaml`. A route with no `fallback_providers` of its own inherits it.

Each Profile's chain is `fallback_providers` in its `hermes_profiles` entry, and default's and health's subagent chain is `delegation.fallback_providers` there ([running.md](running.md#config)). `hermes -p <name> fallback list` shows a Profile's chain.

To check it, ask for a model OpenCode Go doesn't have: `docker exec hermes hermes chat --oneshot --provider opencode-go -m no-such-model -q "Reply with ok."` should answer from glm-5.3-flash, with a "Model fallback" notice. A bad `OPENCODE_GO_API_KEY` in the exec env doesn't work as a test, since the Profile's `.env` wins.

## Adding a Profile

1. Add it under `hermes_profiles` in [`hermes.yaml`](../../../ansible/services/hermes.yaml): its `key_sets` ([keys.md](keys.md)), its `config` (at least `model.default`, `fallback_providers` from another model family, and `plugins.enabled`), and for a Kanban Profile its `description`. The settings every Profile shares, hardening included ([safety.md](safety.md#hard-deny-rules)), come from `hermes_config` by themselves.
2. To reach it from Discord, add a `gateway.profile_routes` entry to default's `config`. Kanban Profiles need no route.
3. Add a row to the table above, commit, and Deploy hermes from `main` ([running.md](running.md#deploying-hermes)). The Deploy creates the Profile, writes its config and keys, and restarts the container.
4. Write its `SOUL.md` in `/opt/data/profiles/<name>/` (Hermes drafts it, the user approves it).
