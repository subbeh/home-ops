---
covers:
  - ansible/services/tasks/hermes-*.yaml
---
# Running Hermes

Hermes commands run inside the container on the vps: `docker exec -it hermes hermes <command>`, adding `-p <profile>` for a Profile other than default.

## Deploying hermes

A hermes Deploy recreates the container, so it restarts every Profile at once and kills running Kanban workers ([kanban.md](kanban.md)).

1. **Deploy from `main` only**, after the change has landed there. A Deploy from a branch or worktree puts that branch's `hermes.yaml` live and undoes anything else already on `main`; this has reverted another change before.
2. **Check for running cards**: `docker exec hermes hermes kanban list`. If any are running, wait, or accept that they rerun from the start.
3. **Preview, then Deploy** ([deploy.md](../../runbooks/deploy.md)):

   ```sh
   just ansible::playbook services --tags hermes --check --diff
   just ansible::playbook services --tags hermes
   ```

The Deploy also runs the six post-tasks: it writes the config ([Config](#config)) and each Profile's keys ([keys.md](keys.md)), keeps Kanban notices plain, sets up the hourly config history ([Rolling back config](#rolling-back-config)) and vault history ([vault.md](vault.md#history-and-rollback)), and a daily 04:20 clear of the package caches: Hermes's plugin-manager uv cache (`cache/uv`) and every home's `.npm`, which agents' `npx --package renovate@latest` runs grow by about 200 MB per Renovate version. Its output is hidden (`no_log`), since it renders secrets.

Settings that Hermes owns (`SOUL.md`, skills, memories, cron jobs, installed plugins) don't change with a Deploy: they're made by hand inside the container and survive recreates in the data dir. Record each lasting one as a line in `hermes.yaml`'s header and update these docs, since no hook catches changes made only on the vps.

## Config

Every Profile's `config.yaml` settings live in [`hermes.yaml`](../../../ansible/services/hermes.yaml)'s vars. A change goes through a commit on `main` and a Deploy; `hermes config set`, `/model` and `hermes model` don't make lasting changes. The [`hermes-profile-config`](../../../ansible/services/tasks/hermes-profile-config.yaml) post-task writes the first two of three groups:

- **Shared, read-only**: `hermes_config` holds what every Profile shares: approvals and deny rules, hardening, auxiliary and delegation models, subagent and goal caps, web backends, speech-to-text, the Kanban dispatcher and the proxies the Webapp trusts. The Deploy writes it to `/opt/data/hermes/managed/config.yaml` on the vps, root-owned and mounted read-only at `HERMES_MANAGED_DIR`. That is Hermes's managed scope: it overrides each Profile's `config.yaml` key by key, `hermes config set` refuses those keys, and Hermes drops them from a Profile's file when it next saves it.
- **Per Profile, merged**: each `hermes_profiles` entry's `config` holds that Profile's own keys (model, fallback, plugins, toolsets, routes, MCP servers, working dir). Each Deploy creates a listed Profile that's missing (`hermes profile create`, no clone), merges those keys into its `config.yaml`, writes a Kanban Profile's description into `profile.yaml`, and restarts hermes when anything changed. A key Hermes or a Profile changed in between goes back on the next Deploy.
- **Hermes's own**: keys left out of both stay as Hermes writes them: `/sethome`, "Always Allow" answers (`command_allowlist`), toolset tracking and version stamps.

Confusing part: a key dropped from the vars stays in the `config.yaml` files with its last value; delete it there by hand. And a shared key is only in the managed scope, so a Deploy without the read-only mount, such as from an old branch, puts every Profile back on Hermes's defaults, `smart` approvals included.

Check a value with `docker exec hermes hermes -p <profile> config get <key>`, which shows the merged result.

## Everyday tasks

- **Add a Profile**: [profiles.md](profiles.md#adding-a-profile).
- **Rotate or add a key**: [keys.md](keys.md#rotating-a-key).
- **Change a Profile's model**: `model.default` in its `hermes_profiles` entry, the table in [profiles.md](profiles.md), commit, and Deploy ([Config](#config)).

## Rolling back config

Hermes edits its own config, so a Deploy can't restore it. Instead, the `hermes-config-history` post-task sets up a local git repo that snapshots it every hour.

- **What's kept**: the hand-edited files only, at the data dir's root (the default Profile) and in each Profile's home. That means `config.yaml`, `profile.yaml`, `SOUL.md`, `.env`, `auth.json`, `memories/`, `skills/` and `cron/jobs.json`. The allowlist is [`config-history-exclude`](../../../ansible/services/data/hermes/config-history-exclude). Sessions, logs, caches and databases never enter the history.
- **When**: a host cron job, run as the `apps` user at :50 each hour, commits whatever changed, with an empty message. In an hour with no change it commits nothing. Restic's backup on the hour then picks the repo up, so nothing is ever pushed.
- **Where**: the git dir is `/opt/data/hermes/config-history`, beside the data dir rather than in it. The container never sees it, so Hermes can't rewrite its own history. Its `core.worktree` points at the data dir, so every command passes `--git-dir` and runs as `apps`, which owns the files.

On the vps, from `/opt/data/hermes/data`:

```sh
alias hgit='sudo -u apps git --git-dir=../config-history'
hgit log --format='%h %ci' --stat     # which hours changed what
hgit log -p -- config.yaml            # one file's earlier versions
hgit checkout <commit> -- config.yaml # restore that file as of <commit>
hgit checkout <commit> -- .           # restore every tracked file as of <commit>
```

A restore writes into the live data dir. Run `docker restart hermes` afterwards so the gateway reloads it. The next hourly run commits the rollback as a new snapshot, so the history only ever grows.

## Health and logs

- **Gatus** checks one endpoint, `hermes`: the Webapp's `/api/status` reports the gateway running, every platform (push) connected, and sign-in required. The public status only counts platforms, so `docker logs hermes` says which one dropped.
- **Logs**: `docker logs hermes` on the vps.
- **Model calls**: a line per call (`API call #`) in the Profile's `logs/agent.log`, with its model, tokens and latency. Spend: [profiles.md](profiles.md#models-and-costs).
- **Quick model check** for one Profile: `docker exec hermes hermes -p <profile> chat --oneshot -Q -q "Reply with ok."`.

## Common failures

| Symptom | Cause and fix |
|---|---|
| A non-default Profile fails every model call | Its key is missing. Is it listed under `hermes_profiles` with the `model` Key set, and was hermes Deployed since? Check its `.env` has the managed block. |
| A rotated key isn't used | The key changed in BWS but hermes wasn't Deployed since. Deploy. |
| Cards wait about 15 minutes after a Deploy | The hostname isn't fixed. `docker inspect hermes --format '{{.Config.Hostname}}'` must print `hermes`; a Deploy from an old branch can undo it. Deploy from `main`. |
| The default Profile replies to a card notice by reading `kanban.db` | A subscription is on `notify+wake`. Deploy hermes, which switches it back and re-adds the triggers. |
| The Webapp acts as if served over plain http behind traefik | `webapp.public_url` in default's config is wrong, or the services network's subnet changed since the last Deploy, so traefik's `X-Forwarded-Proto` is ignored. Deploy hermes (setup step 2 in the header). |
| `hermes` is down in Gatus | The gateway crashed, or push dropped. Check `docker logs hermes`; a restart (`docker restart hermes`) reconnects. |
| `heartbeat blocked for more than 10 seconds` in the log, then a Kanban worker dies | The gateway's code is being re-read from disk because the vps is short of memory. Check `swapon --show` lists `/swapfile` ([safety.md](safety.md#gateway-stalls)). |
| The container restarts under load | It hit its memory cap. Check `docker stats hermes`, and how many Kanban workers were running: more than two means `kanban.max_in_progress` is unset or the gateway wasn't restarted after setting it ([safety.md](safety.md#resource-limits)). |
