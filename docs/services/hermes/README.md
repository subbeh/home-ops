---
covers:
  - ansible/services/hermes.yaml
---
# Hermes

[Hermes Agent](https://hermes-agent.nousresearch.com/docs/) is a self-hosted AI assistant. Here it is the `hermes` Service on the vps: you talk to it in Discord or the Hermes Mobile app, it runs on [OpenCode Go](https://opencode.ai/docs/go/) models, and a small team of AI workers takes on bigger goals through a Kanban board. These pages explain how it is set up and why, for someone who knows Docker but not Hermes.

## The pieces

```text
 Discord ── one bot ──┐
                      ▼
 ┌─────────────── hermes container (vps) ───────────────┐
 │  gateway ── routes each message to a Profile          │
 │    ├─ default        the assistant you chat with      │
 │    ├─ ops            the homelab specialist, in #ops  │
 │    ├─ health         the health coach, in #health     │
 │    ├─ orchestrator ┐                                  │
 │    ├─ researcher   │ the Kanban team: they work on    │
 │    ├─ writer       │ cards, never chat in Discord     │
 │    └─ reviewer     ┘                                  │
 │  dashboard (port 9119) ◄── traefik ◄── hermes.vps.sbbh.cloud
 │  Webapp (port 9120) ◄── traefik ◄── hermes-app.vps.sbbh.cloud ◄── Hermes Mobile
 │  plugins: memory wiki, Langfuse traces, delegation    │
 │  /opt/data: every Profile's files, kanban.db          │
 │  /vault: the notes vault, synced with the laptop      │
 └────────┬──────────────────────────────────────────────┘
          │ /run/docker-proxy/proxy.sock (read-only mount)
 docker-socket-proxy ── container list and logs only ──► Docker
```

- **Container**: one `hermes` container runs everything ([`hermes.yaml`](../../../ansible/services/hermes.yaml)). Its data dir, `/opt/data/hermes/data` on the vps, is `/opt/data` inside, and restic backs it up hourly with every other Service.
- **Gateway**: the long-running Hermes process (`gateway run`). It holds the Discord connection, runs each conversation and dispatches Kanban cards.
- **Profile**: one persona of Hermes, with its own model, persona (`SOUL.md`), memory, skills and keys. All Profiles live in the one container and share its filesystem and its Discord bot. See [profiles.md](profiles.md).
- **Dashboard**: Hermes's web UI for sessions, config and logs, at <https://hermes.vps.sbbh.cloud> behind basic auth.
- **Hermes Mobile**: the official phone app, which reaches every Profile through the gateway's Webapp at <https://hermes-app.vps.sbbh.cloud>, signed in with the dashboard's password, and pushes replies and approval prompts. See [mobile.md](mobile.md).
- **Plugins**: installed into the data dir, so they survive a container recreate. hermes-memory-wiki adds long-term notes, langfuse sends traces to Langfuse Cloud, and advanced-delegation picks the model for subagents ([profiles.md](profiles.md#models-and-costs)). The ops Profile also gets the homelab plugin, and the health Profile the googlehealth plugin, both in this repo ([profiles.md](profiles.md#the-homelab-plugin), [profiles.md](profiles.md#the-health-profile)). So is renovate-cards, in ops, for [merging Renovate PRs from the app](safety.md#merging-from-the-app).
- **Socket proxy**: the separate `docker-socket-proxy` Service lets Hermes list containers and read their logs, and nothing else. See [safety.md](safety.md).
- **Tasks**: the default Profile reads and changes your aven tasks over MCP. See [Tasks over MCP](#tasks-over-mcp). The ops Profile only files homelab problems and its own live fixes in the `home-ops` inbox. See [Filing tasks](profiles.md#filing-tasks).
- **Workouts**: the default and health Profiles read your openGym workouts, routines and weigh-ins, log workouts and write routines, over MCP. See [Workouts over MCP](#workouts-over-mcp).
- **Vault**: a folder of markdown notes, synced with the laptop and mounted at `/vault`, where default and the Kanban Profiles keep their notes and the health Profile reads your records in `health/` and keeps its coach log in `health/coach/`, with an hourly git history. See [vault.md](vault.md).
- **Web**: web search goes to the `searxng` Service, and page reads go to the `crawl4ai` Service on nuc-svc. See [Web search and page reads](#web-search-and-page-reads).

Why one container and not one per bot: the vps has little memory free, and each extra gateway costs about 400 MiB. So every new bot is a new Profile, never a new container. The price is weaker isolation between Profiles, covered in [safety.md](safety.md).

## How a message flows

1. You post in Discord. Only the users in `DISCORD_ALLOWED_USERS` get an answer.
2. In the home channel (`DISCORD_HOME_CHANNEL`), Hermes answers without being mentioned and opens a thread for each conversation. Scheduled jobs deliver to the [Hermes Mobile app](mobile.md). Elsewhere, mention the bot.
3. The gateway runs in multiplexed mode: one bot serves several Profiles. It checks `gateway.profile_routes` in the default Profile's `config.yaml` for a route matching the channel, thread or user. The most specific match wins, and a channel route also covers that channel's threads.
4. Two routes exist: #ops and its threads go to the **ops** Profile, and #health and its threads to the **health** Profile. Every other message falls to the **default** Profile: routing isn't a deny list, so the Discord allowlist is what keeps strangers out.
5. A route whose target Profile doesn't exist makes the gateway reject the message. It doesn't fall back to default.
6. That Profile answers. It may spawn subagents on cheaper or stronger models ([profiles.md](profiles.md)), and it asks you in Discord before any dangerous command ([safety.md](safety.md)).
7. Asking default, in a new Hermes Mobile chat, to start a goal with `kanban_create` and triage on hands it to the Kanban team instead. Its progress and deliverable come back in that chat ([kanban.md](kanban.md)).

Upstream: [multi-profile gateways](https://hermes-agent.nousresearch.com/docs/user-guide/multi-profile-gateways).

## Tasks over MCP

The default Profile manages aven tasks through the `aven-mcp` container, which runs beside the sync server in the `aven` Service ([`aven.yaml`](../../../ansible/services/aven.yaml)):

- **A device of its own**: `aven-mcp` runs `aven mcp --http --sync`, a synced aven device with its own database, so tasks Hermes creates show up on your other devices, and yours reach Hermes within the 30-second sync interval. The sync server alone can't serve MCP: it only relays encrypted changes and can't read a task.
- **Connection**: Hermes reaches `http://aven-mcp:3747/mcp` over the services network. No port is published. Hermes's `config.yaml` sends `Authorization: Bearer ${AVEN_MCP_TOKEN}`, and Hermes fills that in from the Profile's `.env` (the `aven` Key set in [keys.md](keys.md)).
- **Scope**: Hermes should use only the `default` aven workspace, but aven can't enforce that: the token gives full access to every workspace, with no read-only mode, and the vps device stores all of them, work included. So the limit is soft: the server defaults to `default`, Hermes isn't given the `list_workspaces` tool, and its memory holds the rule. Of the other Profiles only ops gets the token, for two tools that can only file inbox tasks in `home-ops` and add notes to those ([profiles.md](profiles.md#filing-tasks)).

The join and config steps are in `aven.yaml`'s header.

## Workouts over MCP

The default and health Profiles answer questions about your training, such as "what's my bench 1RM?", and logs workouts and creates and changes routines in openGym, through the `opengym-mcp` container in the `opengym` Service ([`opengym.yaml`](../../../ansible/services/opengym.yaml)):

- **Tools**: logging workouts and creating and changing routines; reading routines and the week plan, workouts and set-by-set sessions, estimated 1RMs, muscle balance, programmes, the exercise library and body weight. Its numbers come from the same code as openGym's Stats screen. Upstream: [MCP over HTTPS](https://github.com/DuarteSantos8/openGym/blob/main/docs/MCP_REMOTE.md).
- **Connection**: Hermes reaches `http://opengym-mcp:3100/mcp` over the services network, with `Authorization: Bearer ${OPENGYM_MCP_TOKEN}` from the Profile's `.env` (the `opengym` Key set in [keys.md](keys.md)). No port is published, and openGym's public `/mcp` route stays off.
- **Scoped writes**: the token is a scoped openGym API token that may change Workouts and Plans & routines and only see Body weight, Body measurements and Notes, so openGym itself refuses any other write. Hermes's approvals cover terminal commands, not MCP calls, so `config.yaml` hides `delete_routine`: delete routines in the app. It isn't a sign-in: it can't reach the account, and you revoke it alone under Settings > Integrations > API tokens. `opengym-mcp` holds no data; it reads through `opengym-api` with the token.
- **No expiry**: the token never expires, so revoke it in openGym if it leaks, then make a new one and update BWS.

Only default and health get the token. The setup steps are in `hermes.yaml`'s header (steps 20 and 21).

## Web search and page reads

Hermes has two web tools, and each goes to its own backend:

| Tool | Backend | Why |
|---|---|---|
| `web_search` | The `searxng` Service ([`searxng.yaml`](../../../ansible/services/searxng.yaml)) at `http://searxng:8080` | Free. Searches were about three quarters of the Firecrawl credits, at about 2 credits each |
| `web_extract` (page reads) | The `crawl4ai` Service ([`crawl4ai.yaml`](../../../ansible/services/crawl4ai.yaml)) on nuc-svc, at `https://crawl4ai.svc.sbbh.cloud` | Free, and it fetches from the home IP: a reader on the vps would fetch from a datacenter IP, which Cloudflare-fronted sites block. A read it can't get retries once through Tavily (free tier about 1,000 credits a month). A self-hosted Firecrawl was the other option, but it needs seven containers, more memory than nuc-svc has, and a proxy for auth |

- **Where it's set**: every Profile with the `web` Key set (default, orchestrator, researcher, writer, reviewer and health) uses `web.search_backend: searxng` and `web.extract_backend: crawl4ai`, which `hermes_config` pins for every Profile (setup step 15 in [`hermes.yaml`](../../../ansible/services/hermes.yaml)'s header). `SEARXNG_URL`, `CRAWL4AI_URL` and `CRAWL4AI_API_TOKEN` reach each Profile's `.env` through the `web` Key set ([keys.md](keys.md)).
- **The crawl4ai plugin**: Hermes has no built-in Crawl4AI backend, so a community plugin adds one. It's kept in the repo at [`ansible/services/data/hermes/crawl4ai/`](../../../ansible/services/data/hermes/crawl4ai/), vendored from a reviewed commit and changed here, and each Deploy copies it into every web Profile's own `plugins/` dir. It refuses private addresses first, then sends each URL to the Service's `/crawl` endpoint with the Bearer token, stealth on and `wait_until: load` (`/md` takes no per-request options; the server refuses `magic` from a request). A read that comes back blocked, such as a Cloudflare or Akamai challenge or an HTTP 403, 429 or 5xx, retries once through Hermes's own Tavily provider. When that fails too, the error names crawl4ai's block reason and Tavily's. In testing Tavily read pages behind Cloudflare's challenge but not Akamai's.
- **Reaching it**: home ingress names have no public record. The hermes container maps `crawl4ai.svc.sbbh.cloud` to HAProxy on OPNsense in its `etc_hosts` and reaches it over the tailnet's subnet route, the same way Gatus does.
- **The pins matter**: without them Hermes autodetects one backend for both tools, and a paid key wins over `SEARXNG_URL`. A pin is strict: past the plugin's Tavily retry, which covers blocked reads and the Service's 5xx errors, a crawl4ai that can't be reached at all fails `web_extract` until you pin `web.extract_backend tavily` again. The Tavily and Firecrawl keys reach each Profile for that.
- **Internal only**: `searxng` has no Traefik route. Only containers on the services network reach it.
- **Engines**: `ansible/services/data/searxng/settings.yml` keeps a short engine list. Some engines block datacenter IPs like the vps's; drop one that keeps showing in a response's `unresponsive_engines`.
- **No keyless vendors**: every Profile sets `web.keyless_fallback: false` (setup step 17). Otherwise a Profile without a backend or key, or a failed call, would spread queries across the free tiers of Exa, Parallel, Firecrawl and Keenable.
- **Credits**: none for reads crawl4ai gets. Tavily spends credits only on the blocked reads it retries, or on every read when it's pinned again; check them in its dashboard.

## Planning and focus skills

Four skills in the default Profile help start the day and start and finish tasks. Three of them work on aven tasks in the default workspace only, and their tone is direct and warm: no guilt, no streaks, never a wall of overdue items.

- **plan-day**: opens with last night's sleep and recovery, asks about energy and soreness, then helps pick 1-3 tasks for today, each with a two-minute first step, and adds a training slot or rest that follows recovery ([Training in plan-day](profiles.md#training-in-plan-day)). Picks get today's due date and a note with that step. It names at most one stalled task (active, no update or note for 3+ days).
- **start-task**: gives one ~2-minute first step and offers a 10-25 minute session. A one-off cron job (`in <N>m`) posts the single check-in to the thread at the end; nothing is sent during the session. With no task named it asks which one.
- **morning-brief**: the weather at the USER.md location, the last day's 1-2 top stories per USER.md news topic, with links, where the self-hosting topic holds only new releases of the Services assigned to a Host, up to 7 aven tasks from the default workspace: due today or earlier, active, or high or urgent priority, the user's open GitHub PRs (authored or assigned) with draft, review, checks and conflict state and what someone else did on them since yesterday (reviews, comments, commits), the issues they created or are assigned to that someone else commented on, closed or reopened since yesterday, the Kanban board when it isn't quiet: how many cards are running and blocked, and each blocked or stuck card with how long, and OpenCode Go usage: the shared week and month meters and this month's spend per model, with anything over 75% flagged ([cron jobs](profiles.md#cron-jobs)). It only reads tasks; plan-day picks the day's work. Tell Hermes a new location or topic and the next brief follows it.
- **wrap-up**: marks today's finished picks done, moves carry-overs to tomorrow and clears the due date of dropped ones. On Fridays it adds a recap of the week's done tasks.

plan-day and wrap-up also read the vault's `now.md` and `watching.md` and bring up an open loop when it becomes relevant, once: a ledger in the vault records what plan-day, wrap-up and the morning brief raised, so nothing comes back unless it changed ([vault.md](vault.md#hermess-own-notes)).

morning-brief, plan-day and wrap-up also start on their own each day, at 06:30, 06:45 and 21:00 ([cron jobs](profiles.md#cron-jobs)). Run one by typing `/plan-day`, `/start-task <task>`, `/wrap-up` or `/morning-brief` as a message, or through Discord's `/skill` command: Hermes registers one `/skill` command with autocomplete instead of one command per skill, so these don't show in the command picker on their own. The skills live only on the vps, in `/opt/data/skills/productivity/` (setup steps 11 to 13 and 19 in [`hermes.yaml`](../../../ansible/services/hermes.yaml)'s header). After editing one, run `/reload-skills` in Discord.

## Trip planning

The default Profile's **moto-trip-planning** skill plans a multi-day motorcycle trip: a check-in on the rider profile and the trip's brief, then route and camps, gear and packing, and safety checks, written to the vault's `notes/bike/<trip>/`. Its Kurviger steps need a browser logged in on the laptop, so in Hermes it skips them and says they're still to do. Its source lives in another repo; the copy on the vps is refreshed by hand (setup step 22 in [`hermes.yaml`](../../../ansible/services/hermes.yaml)'s header).

## Read next

| Page | Answers |
|---|---|
| [profiles.md](profiles.md) | Which Profiles exist, their models and jobs, cron jobs, model costs and Langfuse, how to add a Profile |
| [keys.md](keys.md) | How keys get from Bitwarden into each Profile, and why not through the dashboard |
| [kanban.md](kanban.md) | How a goal becomes cards, the review loop, following a goal in the app, quota alerts, what a Deploy does to running cards |
| [safety.md](safety.md) | Approvals, the socket proxy, resource limits, what one Profile can see of another, how ops looks at, Deploys and fixes live Hosts |
| [mobile.md](mobile.md) | How the phone app reaches Hermes, its sign-in, setup, and what still needs Discord |
| [vault.md](vault.md) | Where the notes vault lives, which Profiles write it, the notes Hermes keeps there, its hourly history and how to roll a note back |
| [running.md](running.md) | Deploying hermes, rotating a key, rolling back config, reading logs, common failures |

The one-time setup steps (installing plugins, writing SOUL.md files, creating cron jobs, ...) are the checklist in [`hermes.yaml`](../../../ansible/services/hermes.yaml)'s header. Every Profile's `config.yaml` settings come from that file's vars through a Deploy ([running.md](running.md#config)).
