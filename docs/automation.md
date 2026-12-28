---
covers:
  - .github/workflows/**
  - .renovaterc.json5
  - .renovate/**
  - ansible/services/semaphore.yaml
  - ansible/services/tasks/semaphore-bws.yaml
---
# Automation

How these pieces connect to each other is in [overview.md](overview.md). Only Version Bumps Auto-deploy: hand edits to Services, the role, group_vars or inventory are deployed by hand, because their blast radius is unpredictable and the role recreates every container it touches.

## Renovate

The hosted Mend Renovate GitHub App ("Renovate Only", mode "Scan and Alert") reads `.renovaterc.json5` from `main`, which extends the presets in `.renovate/` (also fetched from `main`, so config changes only take effect once pushed). Commits are semantic (`fix(container): update image x ( a ➔ b )`), and the "Dependency Dashboard" issue lists every dependency, pending update and config problem.

| Target | Found by | Automerge |
|---|---|---|
| Service images (`ansible/services/*.yaml`) | custom regex manager on `image:`, digests pinned | patch + digest, as a PR, after 3 days |
| Semaphore (image and annotated `bws` version) | same, plus the annotated-dependency regex manager | never |
| agent-manager's image, and the Arch base it's built on (`images/agent-manager/Dockerfile`) | same; built-in for the base | never |
| GitHub Actions | built-in, digests pinned | minor, patch and digest, as a PR, after 3 days |
| Terraform providers | built-in; lock files refreshed monthly | minor + patch, as a PR |
| mise tools (`.mise/config.toml`) | built-in | minor + patch, straight to `main` (no PR, no checks: those only run on PRs) |
| Ansible collections (`requirements.yml`) | built-in | never; `oxlorg.opnsense` moves with the OPNsense firmware, and its PRs say so |

Anything not listed (e.g. minor or major image bumps) waits for a manual merge. Meilisearch minor and major bumps don't even open a PR until you tick them under "Pending Approval" on the dashboard: an upgrade needs one start with `--upgrade-db`, and should follow the version karakeep's compose file pins. SearXNG's tags are a date plus a commit, compared by date only: a new day is a patch and automerges, a new month or year waits. unifi's MongoDB never gets a PR past the newest version the UniFi Network Application supports, because Mongo can't be downgraded. A merged Renovate PR Auto-deploys no matter who merged it. Hermes reviews the waiting ones each morning and posts most of them in the app as [a card with a Merge button](#merge-from-the-app-githubworkflowsmerge-renovateyaml).

- **Release age**: updates younger than 3 days wait on the dashboard under "Pending Status Checks"; the PR's `renovate/stability-days` check turns green once they're old enough. Releases without a timestamp (most digests) aren't held.
- **Pin digest PRs** ("pin dependencies") add `@sha256:` to new or unpinned images. They never automerge. Merging one Auto-deploys every Service it touches (but never Semaphore or agent-manager), which recreates their containers with the same image.
- **PR automerge** relies on the repo's "Allow auto-merge" setting. To annotate a pinned version so Renovate tracks it, put this comment on the line above the version:

```yaml
# renovate: datasource=github-releases depName=owner/repo
```

## PR check (`.github/workflows/check.yaml`)

Every PR also gets a Terraform Cloud check: a speculative plan of each stack the PR touches, posted by TFC itself.

The check uses no secrets and runs with only `ANSIBLE_CONFIG=ansible/ansible.cfg` set (no mise), the same as Semaphore. It runs:

1. A syntax check of the services, pve, hosts, hosts-update and host-fix playbooks.
2. A load of every Service definition (the syntax check never parses them).
3. A check that the generated docs are current.
4. `renovate-config-validator --strict`.

## Image build (`.github/workflows/image-agent-manager.yaml`)

A push to `main` that touches `images/agent-manager/` builds the agent-manager Service's image and pushes it to `ghcr.io/subbeh/agent-manager`, tagged with the run number. It uses only the workflow's own token. Renovate then opens a PR with the new tag; merge it and deploy by hand ([services/agent-manager.md](services/agent-manager.md#deploying)).

## Auto-deploy (`.github/workflows/deploy.yaml`)

Only merged Renovate Version Bumps Auto-deploy. Hand edits are always deployed by hand ([runbooks/deploy.md](runbooks/deploy.md)).

1. A push to `main` that touches `ansible/services/*.yaml` starts the workflow.
2. It continues only if the commit belongs to a PR opened by `renovate[bot]`. The Services to deploy are that PR's changed Service files, minus `semaphore` and `agent-manager`.
3. It joins the tailnet as an ephemeral `tag:ci` node and starts a Semaphore task with those Services as tags.
4. It polls until the task succeeds or fails, and mirrors the result. Only the status and the task link are logged (the repo is public); the output stays in Semaphore.

Known limits:

- A bumped Service assigned to more than one Host (today only restic) makes the run fail, since the playbook then requires `--limit`. Bumps of single-Host Services on different Hosts deploy together.
- Semaphore clones `main` when the task starts, so a push that lands in between rides along.
- There's no automatic rollback: revert the PR and deploy by hand.

GitHub secrets it needs, all written by `terraform/tfe-admin` ([terraform.md](terraform.md)):

- `TS_OAUTH_CLIENT_ID`, `TS_OAUTH_SECRET`: the `tag:ci` OAuth client, created by the `tailscale` stack.
- `SEMAPHORE_API_TOKEN`: from Bitwarden.

The Semaphore project and template IDs aren't secret; they're in the workflow's `env`.

## Merge from the app (`.github/workflows/merge-renovate.yaml`)

Merge in Hermes Mobile's `/renovate` ([services/hermes/safety.md](services/hermes/safety.md#merging-from-the-app)) starts this workflow with the PR number and the commit that was reviewed. It squash-merges the PR, and the merge starts the Auto-deploy like any other. It refuses unless all of these hold:

- `renovate[bot]` opened the PR, from a branch of this repo, and it's open against `main`.
- Its head is still the reviewed commit. GitHub checks that once more while merging.
- The `check` job passed, and no other check or status is pending or failed.
- It only edits files matching `ansible/services/*.yaml`, and none of `semaphore.yaml`, `hermes.yaml` and `agent-manager.yaml`.

A refusal ends the run green, with the reason as a warning: it's an answer, and a red run would have Hermes diagnose it as a failure. A red run means the merge itself failed.

It needs the GitHub secret `RENOVATE_MERGE_TOKEN`, a fine-grained token for this repo only with Contents: write. `terraform/tfe-admin` copies it from Bitwarden ([terraform.md](terraform.md)). A merge made with the workflow's own `GITHUB_TOKEN` wouldn't start the Auto-deploy. When the token expires, the runs go red: put a new one in Bitwarden and run `just tf::apply tfe-admin`.

## Semaphore

Semaphore runs the services playbook for Auto-deploys, the hosts-update playbook when you start it by hand ([runbooks/deploy.md](runbooks/deploy.md#host-updates)) or approve a Host in ops' monthly round ([services/hermes/profiles.md](services/hermes/profiles.md#monthly-host-updates)), and the host-fix playbook when you approve a live fix by Hermes's ops Profile ([services/hermes/safety.md](services/hermes/safety.md#the-fix-tool)), at `https://semaphore.vps.sbbh.cloud`.

- It's never Auto-deployed itself: recreating its container would kill the running task. Deploy it by hand with `--tags semaphore`. Its Renovate PRs never automerge.
- It runs one task at a time, so concurrent Auto-deploys queue, also behind a live fix or a Host update.
- The image has no `bws`, so a pre-task installs the pinned musl build into `/opt/data/semaphore/bin`.
- It installs the collections from Galaxy before a template's first run, again when `requirements.yml` changes, and again after its container is recreated, which loses the record of the install. That run fails while Galaxy is down, Auto-deploys included, so don't Deploy semaphore then. `hosts-update` and `host-fix` need no collections and skip the install.
- Tasks don't inherit the container's env. `BWS_ACCESS_TOKEN` (Bitwarden `SEMAPHORE_BWS_ACCESS_TOKEN`, from a dedicated machine account) is forwarded to them, and `ANSIBLE_CONFIG` is set for them, both on the container, so the variable group stays empty.
- The one-time UI setup (key, repo, inventory, variable group, template, API token, the `hermes-ops` Task Runner user) is at the top of `ansible/services/semaphore.yaml`.
