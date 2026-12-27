---
covers:
  - ansible/services/docker-socket-proxy.yaml
  - ansible/playbooks/files/sudoers-ops
  - ansible/services/data/hermes/renovate-cards/**
  - .github/workflows/merge-renovate.yaml
---
# Safety

Hermes reads the web and runs commands, so a web page can try to steer it (prompt injection). These are the guards, and what they don't stop. Upstream: [security](https://hermes-agent.nousresearch.com/docs/user-guide/security).

## Manual approvals

`approvals.mode` is `manual`. Before a dangerous command, Hermes shows an approval card in the app (Allow Once, Allow Session, Always Allow, Deny) and waits. No answer within 5 minutes counts as Deny.

- Only a signed-in app session can press the buttons; text a plugin injects can't approve.
- Hermes's default mode, `smart`, lets a model approve dangerous commands itself. That's why `hermes_config` pins it to `manual`, read-only for every Profile (setup step 4 in [`hermes.yaml`](../../../ansible/services/hermes.yaml)'s header).
- Runs with nobody to ask, such as cron jobs, get Deny.
- "Allow Session" and "Always Allow" skip the question for that kind of command from then on. Review `command_allowlist` in `config.yaml` now and then.
- `approvals.mode: off` and a session's `/yolo` skip approvals. Don't use them.
- `hermes approvals suggest` proposes allowlist entries from past approvals. Apply only read-only ones: cron runs anything on the allowlist unattended. Its one proposal so far, the whole "script execution via -e/-c flag" class, was rejected.

## Hard deny rules

`approvals.deny` holds globs for commands no Profile should run, pinned read-only for every Profile through `hermes_config` ([running.md](running.md#config)). A match is blocked outright, with no approval card, even under `/yolo`. So a mis-tap on a card can't let one through. Setup step 17 in [`hermes.yaml`](../../../ansible/services/hermes.yaml)'s header says why. Upstream: [security](https://hermes-agent.nousresearch.com/docs/user-guide/security).

| Blocks | Globs |
|---|---|
| Deleting the data dir | `*rm -rf /opt/data*`, `*rm -fr /opt/data*` |
| Permissions on Profile homes | `*chmod */opt/data*`, `*chown */opt/data*` |
| Piping a download into a shell | for `curl` and `wget`, each with `sh` and `bash`: `*curl *\| sh`, `*curl *\| sh *`, `*curl *\|sh`, `*curl *\|sh *`, `*curl *\| sudo sh*` |
| Writing `config.yaml` or `.env` | for each file: `*>*config.yaml`, `*>*config.yaml *`, `*tee *config.yaml*`, `*sed -i*config.yaml*`, `*cp *config.yaml`, `*mv *config.yaml` |

- **Matching**: case-insensitive fnmatch against the whole command and against each command in it (`cd x && rm …`). That's why every glob starts with `*`. `cp` and `mv` match only when the file is the last argument, so copying a config out still works.
- **Test a change**: `hermes -p <name> approvals test -- "<command>"` runs the real guards without executing anything. Exit 3 means denied.
- **Not blocked**: `hermes config set` (it doesn't name the file, though it refuses every key `hermes_config` pins), reads such as `cat config.yaml`, and `curl … | jq` or `| grep sh`.
- **Terminal only**: the globs see terminal commands, not the write_file and patch tools. Those already refuse the Profile's own `config.yaml`, but not another Profile's; the Deploy writes a Profile's own keys back, and nothing in the container can change the shared ones. Relative paths, `python -c` and similar also get past the globs. Like the rest of this page, they stop mistakes, not a determined attacker.

## The Docker socket proxy

Hermes may list containers and read their logs, so it can tell what's wrong with a Service (the `ops` Profile's [homelab plugin](profiles.md#the-homelab-plugin) does). It gets that through the [`docker-socket-proxy`](../../../ansible/services/docker-socket-proxy.yaml) Service ([wollomatic/socket-proxy](https://github.com/wollomatic/socket-proxy)), never the Docker socket itself:

- The proxy allows only `GET` on `/containers/json` (the list) and `/containers/<id>/logs`. Everything else gets 403 or 405.
- Inspect stays blocked on purpose: a container's inspect output holds its env, and on the vps that includes the BWS access token, the Semaphore admin password, the restic credentials and the Cloudflare token.
- The proxy has no network at all. It serves a unix socket in its data dir, which only hermes mounts, read-only, at `/run/docker-proxy`. It runs read-only with every capability dropped.
- Confusing part: the docker CLI can't use it. `docker logs` inspects the container first, which the proxy refuses. Talk to the raw API over the socket instead, for example `curl --unix-socket /run/docker-proxy/proxy.sock http://d/containers/json`.

## Resource limits

A runaway agent could get the vps's other Services killed for memory. So the container has its own memory and CPU caps in `hermes.yaml`: 4 GiB and 3 CPUs, of the vps's 7.6 GiB and 4 CPUs.

- **At rest**: about 0.55 GB a minute after a restart, nearly all of it the gateway, which also serves the Webapp. It grows over a day: by about 0.25 GB when last measured, while the old dashboard still ran beside it.
- **Kanban workers**: each running card is a worker process (`agent.managed_worker`, a child of the gateway) of about 290 MB. `kanban.max_in_progress: 2`, pinned in `hermes_config`, lets two run at a time; the rest wait as `ready`. When the vps had half the memory, two at once froze the gateway, which killed both workers. That can happen again if memory runs short ([Gateway stalls](#gateway-stalls)).
- **Swap**: the vps has a 2 GB swapfile, with `vm.swappiness = 100` ([rebuild-vps.md](../../runbooks/rebuild-vps.md)). Docker lets a capped container swap as much again as its cap, so hermes can fill its 4 GiB of RAM and then the whole swapfile.

### Gateway stalls

Symptom: `heartbeat blocked for more than 10 seconds` in `docker logs hermes`, then `Managed worker lost: managed_worker_failed`, and the card's worker dies. It hit research cards that read many pages.

- **Cause**: memory, not a lock. With half the memory and no swap, the vps kept only about 860 MB for its page cache, so the kernel kept evicting Hermes's own code (Python, its venvs) and reading it back from disk: hermes read 841 GB from disk in 20 hours, 10 times more than any other container. A worker shrinks the cache further, and the gateway's event loop then waits seconds on each page it touches.
- **Telling sign**: the loop thread's traceback, printed with each heartbeat line, lands on trivial code (a path join, a `stat`) and differs every time. Check with `workingset_refault_file` in the container's `memory.stat` under `/sys/fs/cgroup/system.slice/docker-<id>.scope/`, and with `/proc/pressure/io`.
- **Fix**: the swapfile, so idle memory (karakeep) goes to disk once instead of Hermes's code being re-read all the time. The vps has since doubled its memory. If stalls come back, set `kanban.max_in_progress` to 1, or give the vps more memory or fewer Services.
- Confusing part: unset isn't unlimited. Hermes then derives a cap from `/proc/meminfo`, which shows the vps's whole memory and not the container's limit, so it allowed 7 workers.
- The gateway reads the cap at startup: after changing it, `docker restart hermes` (check `hermes kanban list` first, since a restart kills running workers).

## What one Profile can see of another

All Profiles share one container and its filesystem. Any Profile with a terminal can read every other Profile's files, `.env` keys and memory. This was a deliberate choice for the vps's memory ([README.md](README.md)): the guards above stop mistakes and casual prompt injection, not a determined attacker who has taken over a Profile.

What that exposes most is ops' Semaphore token. With it, any Profile can run any command as root on every Debian Host and make any OPNsense API call, with no approval: the approval is asked inside this container, by the plugin, and Semaphore runs whatever the token starts. default, health and the Kanban Profiles read web pages, so a page that takes one over could get that far. The user accepted this when ops got [live fixes](#the-fix-tool). The alternative was to have the Semaphore run itself ask through an approval channel outside Hermes, with a webhook Hermes doesn't hold; switch to it if this risk stops being acceptable.

Hermes's `plugins.isolation: host` would run a Profile's plugins in a process of their own, away from other Profiles' plugin code. It stays off for ops: the app connector is a platform adapter, which that mode refuses to load, so ops would lose its app pushes, and `/renovate` would fail because it posts its own message. The terminals could still read the token from disk. Look again if upstream lets platform plugins load in that mode.

In its app chats, default holds the kanban tools beside web and browser, so a page that takes it over could create or edit cards that spend the model allowance. The user accepted this for [goals in the app](kanban.md#following-a-goal-in-the-app). What bounds it today: `kanban.max_in_progress: 2` runs at most two cards at a time ([Resource limits](#resource-limits)), and quota-alerts pushes a [spend spike](kanban.md#quota-alerts).

Langfuse traces carry metadata only, so chat content stays off Langfuse Cloud ([profiles.md](profiles.md)).

## The Deploy tool

The `ops` Profile's `homelab_deploy` ([profiles.md](profiles.md#the-homelab-plugin)) starts a Deploy of one Service through Semaphore, gated like a dangerous command. Upstream: [pre_tool_call](https://hermes-agent.nousresearch.com/docs/user-guide/features/hooks#pre_tool_call).

- A `pre_tool_call` hook in the plugin looks the Service up in `hosts.json`, the list of every Host's Services that each hermes Deploy writes into the plugin dir from `inventory.yml`, without the private ones (`services_private`). Home Services count too, and the approval card names the Host. Refused before any prompt: semaphore (recreating it kills the running task), hermes (ops' own container), a Service on more than one Host, such as restic (the services role refuses it without `--limit`, which the tool doesn't send), and any name not in the list. A missing file refuses everything. The refusal says why; for a name not in the list it leaves the name out, since it may be a private Service.
- For a deployable Service, the hook asks for approval, which posts the usual approval card. Deny, a timeout, an error in the gate, or a run with nobody to ask (cron) starts nothing.
- Each call gets its own `rule_key`, so "Allow Session" or "Always Allow" never covers a later Deploy. The cost: "Always Allow" leaves a dead entry in `command_allowlist`.
- The tool uses the `hermes-ops` Semaphore user's token from ops' `.env` ([keys.md](keys.md)), which the plugin reads per call, outside the terminal. Because Profiles share a filesystem, any Profile's terminal could still read it: the gate stops mistakes, not a determined attacker. Semaphore also lets a task name another playbook than its template's, so the token can start every playbook in the repo.
- `approvals.mode: off` or `/yolo` would skip this gate too.

## The look tool

The `ops` Profile's `homelab_look` runs one command on a Debian Host over SSH, straight from the hermes container, with no approval. ops can then look as much as a diagnosis needs, and only its changes ([the fix tool](#the-fix-tool)) cost a card.

- **The login**: [`hosts.yaml`](../../../ansible/playbooks/hosts.yaml) creates the user `ops` on every Debian Host, with a bash shell and the `systemd-journal` group, so `journalctl` and `systemctl status` need no root. Its sudo list, [`sudoers-ops`](../../../ansible/playbooks/files/sudoers-ops), allows only root reads: `docker ps`, `logs`, `inspect`, `stats --no-stream`, `events` and `images`, `ss -tlnp`, and `pct list` and `status`. A regex pins each one's flags, so docker's global flags, such as `--config`, never pass: with them, a crafted command could run a file the login wrote as root, with no card. `inspect` takes only a format of `State`, `RestartCount`, `Name`, `Created`, `Image` and `HostConfig.RestartPolicy`, since a container's env holds the secrets of no_log Services. `scripts/sudoers-ops.test.sh` (needs Docker) checks the list in a Debian container. OPNsense has no such login.
- **The key**: `OPS_SSH_KEY`, a Bitwarden SSH key item. The hermes Deploy writes it with an SSH config into ops' plugin dir, and `hosts.yaml` authorizes its public half, `OPS_SSH_PUBLIC_KEY`. The first login to a Host remembers its host key; a changed one is refused until its line is removed from `known_hosts` there.
- **Bounded**: a command that runs past 60 seconds is stopped, and the tool returns the last 20,000 characters of each stream.

What it doesn't stop, which the user accepted over a login limited to the sudo list:

- **Plain user**: the login reads every file any user can read, and some Hosts have readable files that hold secrets. What ops reads goes to its model provider and can end up in the app; ops is told never to print secrets, and the tool [masks](profiles.md#the-homelab-plugin) only what looks like one.
- **Other Profiles**: any Profile's terminal can read it, as with the Semaphore token above, and use the login outside the tool.

## The fix tool

The `ops` Profile's `homelab_fix` runs one command on one live Host: as root over SSH on a Debian Host (the Proxmox Hosts included), or one API call on OPNsense. It starts Semaphore's `host-fix` template, which runs [`host-fix.yaml`](../../../ansible/playbooks/host-fix.yaml), so no SSH or API key enters the hermes container and Semaphore logs every run.

- **Targets**: only a Host in `inventory.yml`. Each hermes Deploy writes the list to `hosts.json` in the plugin dir, with each Host's Services, and the playbook checks again. Anything else is refused before any prompt, and a missing file refuses everything.
- **Which Services run where**: the plugin puts that list in the tool's description when it loads, so ops knows a home Service is managed, and in which file, without a tool call. That needs `tools.tool_search.enabled: off` in ops' config (step 24 of the `hermes.yaml` header): by default Hermes shows a plugin tool's description only after a lookup. It costs about 1,400 tokens per call. Private Services (`services_private`) are left out because ops answers in the app, so ops calls a container that isn't listed "not in my list", never unmanaged. It can't read the Service files, so it calls a restart policy or port unchecked unless it read it live.
- **Approval**: the same gate as the Deploy tool, so a Deny, a timeout, an error or a cron run changes nothing, and each call has its own `rule_key`. Cron runs are refused by Hermes's default `approvals.cron_mode: deny`; leave it.
- **The card shows the exact command**: The card may cut a plugin's text without saying so and still offer Approve (Discord's did, at 300 characters; check the app's), and Hermes masks what looks like a secret while the original runs. So the tool refuses a command that doesn't fit (about 230 characters), that Hermes would mask or rewrite, or that isn't plain ASCII. After a Hermes bump, check that a long command's card still ends with its last line, such as "Files a high-priority task.".
- **Every change is recorded**: before the run, the tool files a high-priority task in the `home-ops` inbox with the Host, the reason, the command and the repo change that would make it permanent. When aven can't take it, the fix doesn't run. The playbook adds the outcome as a note, with a link to the output, which stays in Semaphore because it can hold secrets. Later commands of the same fix go on the same task.
- **Look only**: a command ops marks as changing nothing needs approval too, but files no task. The card says so. Nothing checks the mark, so deny a change that carries it. On a Debian Host ops looks with [the look tool](#the-look-tool) instead, so look-only cards are for OPNsense `GET` calls and root reads its sudo list refuses.
- **The output comes back in the same call**: the tool waits up to 2 minutes for the run, well under the 420 seconds Hermes gives a tool call; time on the approval card doesn't count. A run still going by then, for example queued behind an Auto-deploy, returns its link and says so. When Semaphore can't be read after the start, the tool calls the result unknown instead of failing, so ops doesn't run the command twice.
- **Live only**: ops never edits the repo, so the next Deploy can undo a fix. The task is what makes it last.

What a fix can break on its way:

| The fix | What happens |
|---|---|
| Restarts Hermes | The run goes on in Semaphore and its result lands on the task. ops' turn ends, so ask it again |
| Restarts Semaphore, Docker or the vps | The command runs detached from SSH, so a restart of Semaphore doesn't stop it. The run ends without a result: ops calls it unknown, and the task says to look in Semaphore's history |
| Breaks aven | The result is retried for a minute, then the run ends red. Until aven is back, ops can't fix anything: Deploy aven or fix it by hand |
| Cuts off a Host | The run ends red, and the result says the command may still be running |
| Cuts off OPNsense | Hermes and ops stay up, but every home Host is out of their reach. [Getting back in](../../runbooks/opnsense.md#getting-back-in) |

A run is stopped after 30 minutes. Until then it holds Semaphore's one slot, so Auto-deploys wait.

## The update tool

The `ops` Profile's `homelab_update_host` upgrades one Debian Host's packages and reboots it if that's needed, through Semaphore's `hosts-update` template ([profiles.md](profiles.md#monthly-host-updates)).

- **Approval**: the same gate as the Deploy tool, so a Deny, a timeout, an error or a cron run starts nothing, and each call has its own `rule_key`: one approval covers one Host, once.
- **Targets**: one Debian Host, from the list the hermes Deploy writes for [the look tool](#the-look-tool). Anything else, such as `all` or two Hosts, is refused before any prompt, and a missing list refuses everything.
- **One approval can't reach every Host**: Semaphore silently drops a task's limit when "Limit" isn't ticked under the template's Ansible prompts, and would then update every Host. So the tool reads the template first and refuses to start without it.

## Merging from the app

The daily `renovate-reviews` job ([profiles.md](profiles.md#cron-jobs)) files its review in ops' Inbox in [Hermes Mobile](mobile.md), with a push. To merge, type `/renovate` in an ops chat in the app: it offers each reviewed PR, marked ✅ or ⚠️, then shows the one you pick with ops' verdict and asks **Merge #n**, **Skip #n** or **Cancel**. The buttons name the PR, because running `/renovate` again can offer a different PR in the same place. Merge starts the [`merge-renovate.yaml`](../../../.github/workflows/merge-renovate.yaml) workflow, which checks the PR itself, merges it and so starts its Auto-deploy ([automation.md](../../automation.md#merge-from-the-app-githubworkflowsmerge-renovateyaml)). The [renovate-cards plugin](../../../ansible/services/data/hermes/renovate-cards/), in ops only, does both halves: it keeps each PR's verdict from the job's answer, and it runs `/renovate`.

- **No model between pick and merge**: the release notes a verdict is based on are other people's text, so they could talk ops into a wrong ✅, but not into a merge. `/renovate` is a plugin command, so no model runs it, and the PR number and reviewed commit it merges come from the job's pre-check script, never from the answer.
- **Who can merge**: a session in the app, or another Webapp client, which signs in with the Webapp's password ([mobile.md](mobile.md#sign-in)). The command refuses in a messaging chat, whoever types it. Only a picked **Merge** merges: no answer, a timeout, Cancel or anything typed merges nothing.
- **A PR stays offered** until it's merged or skipped, or closes. Skip drops it until a new version gets a new review. A refused or failed merge keeps it, so you can try again, for example once the checks are green. The outcome, merged or why the workflow refused, replaces the command's "Merging #n…" message in the chat, so it stays there even when the app's connection drops while the merge runs.
- **Not offered**: a PR the workflow would refuse anyway, such as semaphore, hermes or a collection. Its verdict is only in the review, and you merge it by hand.

Known limits:

- **The workflow is the guard, not the command**: a `hermes chat` on the gateway counts as local too, so any Profile with a terminal can run `/renovate` and answer its prompts. It can also read `GITHUB_ACTIONS_TOKEN` and start a merge without `/renovate`, and ops has it in its terminal's env. What it can merge that way is a Renovate PR that passes every check in the workflow.
- **The token covers all the user's repos**: with Actions: write it can start, re-run or cancel workflow runs in any of them. The user accepted that over a second token for this repo only. It can't push or merge anywhere.
- **`main` has no branch protection**: nothing but the workflow's checks stands between the merge token and `main`. That token is in Bitwarden and GitHub Actions, and in no Key set, so no Profile's `.env` holds it. A hijacked Profile could still reach it the long way, through ops' Semaphore token: Semaphore's Bitwarden account reads every Service secret ([above](#what-one-profile-can-see-of-another)).
- **A PR that changes without a new version**, for example when Renovate rebases it or a rebuilt tag moves its digest, isn't reviewed again, so its merge answers "the PR changed since the review". Merge it on GitHub.
