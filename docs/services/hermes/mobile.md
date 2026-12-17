---
covers:
  - ansible/services/hermes.yaml
---
# Hermes Mobile

[Hermes Mobile](https://hermesagent.com/docs/user-guide/mobile) is Nous Research's official phone app for Hermes. Here it runs on an Android phone and chats with the vps Hermes beside Discord. Discord is meant to go eventually, once each thing it carries has moved to the app ([What still needs Discord](#what-still-needs-discord)).

## How the phone reaches Hermes

```text
 phone (Tailscale on) ── https://hermes-app.vps.sbbh.cloud ──► traefik (vps, tailnet-only)
                                                                 │
 ┌─────────────── hermes container ────────────────┐             │
 │  gateway ── Webapp listener (port 9120) ◄────────┼─────────────┘
 │    └─ agent switcher: default, ops, health, ...  │
 │  hermes-mobile-app-connector ── push ──► Nous push relay ──► phone
 └──────────────────────────────────────────────────┘
```

- **Webapp**: the app doesn't use the dashboard on port 9119. It uses the gateway's own Webapp listener on 9120, which default's `webapp` keys in [`hermes.yaml`](../../../ansible/services/hermes.yaml) turn on. It's part of the gateway process, so it costs no extra container or memory.
- **Route**: Traefik serves it at <https://hermes-app.vps.sbbh.cloud>. Like every route on the vps, that name points at the vps's tailnet address, so the phone needs Tailscale connected, and no port is open to the internet. Hermes trusts Traefik's `X-Forwarded-Proto` through `dashboard.trusted_proxies`, which the Deploy pins to the services network's subnet.
- **Profiles**: one Webapp serves every Profile. The app's agent switcher picks one per chat, so ops and health are reachable without the Discord routes. No Profile has a gateway of its own.
- **Push**: the `hermes-mobile-app-connector` plugin sends notifications through Nous's push relay to Google's push service. Previews are encrypted on the vps with a key the phone holds, so neither the relay nor Google can read them. The phone needs no connection to the vps for a push. Pairing needs no Nous login on the vps: the app posts the relay's URL to the connector over its signed-in Webapp connection, and the connector mints an install key, stored per Profile in `plugin-data/hermes-mobile-push/pairing.json`, which it sends to the relay as a bearer token.

## Sign-in

- **Password**: the Webapp signs in with the dashboard's basic auth: user `admin` and `HERMES_DASHBOARD_PASSWORD` from the container env ([keys.md](keys.md)). Hermes shares password settings between the dashboard and the Webapp, and the app's sign-in opens the gateway's own login page, which takes it. `HERMES_DASHBOARD_BASIC_AUTH_SECRET` signs the sessions, so a restart keeps the phone signed in; changing the password signs it out.
- **Why not Nous Portal**: upstream recommends Nous Portal OAuth, but its login stores a token in default's `auth.json` that can spend the Nous account's Portal credits, and every Profile's terminal can read that file ([safety.md](safety.md#what-one-profile-can-see-of-another)). Upstream calls a password fine only where the Webapp isn't public; this one is reachable from the tailnet alone, which is the other lock.
- **What a sign-in gets**: everything. Whoever signs in acts as you, in every Profile, ops included, with the same tools, terminal and memory. That was accepted when the task was triaged.
- **Rate limit**: password logins are limited to 10 a minute per client. Traefik is a trusted proxy, so each client counts on its own.
- **Files**: the app opens a file only under one root, `HERMES_DASHBOARD_FILES_ROOT` in [`hermes.yaml`](../../../ansible/services/hermes.yaml). It's `/vault`, so the notes and deliverables a Kanban goal's chat names open from their links ([kanban.md](kanban.md#following-a-goal-in-the-app)), and the health records are browsable too. Files under `/opt/data`, Hermes's own data and the cards' attachments, don't open in the app. The dashboard's Files page shares the root.
- **No extra wall**: don't put Traefik basic auth or another login in front of the route. The app has to reach the Webapp's own gate directly, and an extra layer breaks its probes and WebSocket connections.

## Setup

Step 30 in `hermes.yaml`'s header has the commands. In short:

1. Deploy hermes, which pins the image, turns on the Webapp and adds the route.
2. Check that `hermes -p <profile> plugins list` shows the connector plugin in default, ops and health. It ships installed, but `security.allow_lazy_installs` is off, so nothing puts it back once it's gone: install it and restart where it's missing.
3. On the phone, install the app published by Nous Research: "Hermes Agent by Nous Research" on Google Play, linked from <https://hermesagent.com/mobile>. Look-alike apps exist, with names like "Hermes Mobile", so don't install one found by a store search. Connect to a Self-Hosted Server, enter the URL without a port, sign in as `admin`, and pick the agents.
4. Under Settings > Notifications, set up notifications and send a test.

Confusing part: the app's notification settings warn that orchestrator, researcher, reviewer and writer don't have the connector ready. That's on purpose: they never chat with you, and their notices reach the phone as default's replies in the chat that started the goal ([kanban.md](kanban.md#following-a-goal-in-the-app)).

## Checks

- Gatus's `hermes-app` endpoint reads `/api/status` and expects `auth_required: true`. False would mean an open Webapp; no answer means the Webapp refused to start, for example with no sign-in provider.
- `docker exec hermes hermes webapp --status` says why the listener is off when it is.
- `curl -s https://hermes-app.vps.sbbh.cloud/api/status | jq .auth_providers` lists `basic`.

## What still needs Discord

The app takes chat in any Profile, approval prompts and notifications. These still go through Discord, and each needs its own change before Discord can go:

| Carried by Discord | In the app |
|---|---|
| Cron deliveries (`--deliver discord[:channel]`) | `--deliver inbox` files an agent run in the Profile's Inbox; `--deliver push`, from the connector, for script-only jobs. In use |
| Kanban goal threads and their result uploads ([kanban.md](kanban.md)) | The app chat that started the goal: default reports each card event there and posts the deliverable. In use |
| quota-alerts' `hermes send` | `push`, in use |
| Gatus's `gateway_platforms.discord` check | Goes with the bot |
