---
covers:
  - .github/workflows/deploy.yaml
  - .github/workflows/merge-renovate.yaml
  - terraform/tfe-admin/main.tf
---
# How it fits together

The moving parts, what triggers what, and which credential each part holds. The details live in the linked pages; this page is the map.

## Parts

| Part | Where | Does |
|---|---|---|
| Ansible services role | laptop or Semaphore | Deploys Services as Docker containers to Hosts over SSH ([runbooks/deploy.md](runbooks/deploy.md)) |
| Semaphore | a Service on the VPS | Runs the services playbook for Auto-deploys ([automation.md](automation.md#semaphore)) |
| Renovate | Mend-hosted GitHub App | Opens PRs for new versions, automerges the safe ones ([automation.md](automation.md#renovate)) |
| GitHub Actions | GitHub | `check` on every PR; `merge-renovate` from a Hermes Mobile card; `deploy` after a Renovate merge ([automation.md](automation.md)) |
| Terraform Cloud | org `sbbh-cloud` | Plans every PR, applies `cloudflare` and `tailscale` from `main` ([terraform.md](terraform.md)) |
| `tfe-admin` | laptop, state in TFC | Creates the TFC workspaces and copies secrets into them and into GitHub |
| Tailscale | tailnet | The only network path to any Service; the policy is the `tailscale` stack |
| Bitwarden Secrets Manager | Bitwarden | Every secret; filled from the vault through `.bws.yaml` ([architecture.md](architecture.md#secrets)) |

## A Version Bump, end to end

```mermaid
sequenceDiagram
    participant R as Renovate
    participant GH as GitHub
    participant A as Actions (deploy)
    participant S as Semaphore (VPS)
    participant V as VPS containers
    R->>GH: PR bumping an image in ansible/services/x.yaml
    GH->>GH: check workflow (+ TFC plan if terraform/ or network.yaml changed)
    R->>GH: automerge (patch/digest, after 3 days) or you merge
    GH->>A: push to main touching ansible/services/
    A->>GH: was this a renovate[bot] PR? which Service files?
    A->>A: join tailnet as ephemeral tag:ci
    A->>S: start task, tags = changed Services
    S->>GH: clone main
    S->>V: services playbook --tags x over SSH
    A->>S: poll until success/error
```

The workflow mirrors the task's result, so a failed Deploy shows as a failed workflow run (and GitHub's failure email). The output stays in Semaphore.

## Other changes

| Change | What happens | What you do |
|---|---|---|
| Hand edit to a Service, the role, group_vars or the inventory | Committed straight to `main`; the local hooks run the `check` steps and the deploy workflow skips it | Deploy by hand: `just ansible::playbook services --tags <service>` |
| Minor or major image bump | Renovate opens a PR and waits | Review, merge; it then Auto-deploys like any Version Bump |
| Semaphore bump | Never automerges | Merge, then `--tags semaphore` by hand |
| agent-manager bump, or a change in `images/agent-manager/` | A pushed change builds a new image, which Renovate proposes; never automerges | Merge, then `--tags agent-manager` by hand when no agent is working |
| mise tool (minor/patch) | Renovate commits straight to `main` | Nothing; `mise install` picks it up |
| Ansible collection (`requirements.yml`) | Renovate opens a PR and waits | Review, merge, then `just setup` |
| `terraform/cloudflare` | TFC plans the PR, applies on merge | Nothing |
| `terraform/tailscale` | TFC plans the PR, waits after merge | Confirm the run in the TFC UI |
| Workspace settings or their secrets (`terraform/tfe-admin`) | Nothing runs on its own | `just tf::apply tfe-admin` |
| New secret | Nothing until something reads it | Vault item → `.bws.yaml` → sync; then Deploy, or `just tf::apply tfe-admin` for Terraform/GitHub secrets |

## Credentials

Who holds what, and where it comes from. Everything marked Bitwarden is a Secrets Manager key, filled from `.bws.yaml`.

| Credential | Comes from | Held by | Lets it |
|---|---|---|---|
| `BWS_ACCESS_TOKEN` (laptop machine account) | `.env` | laptop: Ansible, `just tf::` | Read every secret |
| `SEMAPHORE_BWS_ACCESS_TOKEN` (`semaphore` machine account) | Bitwarden → Semaphore container env | Semaphore tasks | Read the Service secrets |
| `SEMAPHORE_ACCESS_KEY_ENCRYPTION` | Bitwarden → Semaphore container env | Semaphore | Encrypt its Key Store; never rotate it casually |
| Semaphore SSH key | Semaphore Key Store; public half in `SEMAPHORE_SSH_PUBLIC_KEY`, authorized on every Debian Host by `playbooks/hosts.yaml` | Semaphore tasks | SSH to the Hosts as their `ansible_user` |
| `HERMES_OPS_SEMAPHORE_TOKEN` (`hermes-ops` user) | Bitwarden → ops' `.env` in the hermes container | hermes | Start Semaphore tasks: Deploys, and any command on any Host ([safety.md](services/hermes/safety.md#the-fix-tool)) |
| `OPS_SSH_KEY` / `_PUBLIC_KEY` | Bitwarden SSH key item → ops' plugin dir in the hermes container; the public half authorized by `playbooks/hosts.yaml` | hermes | Log in to every Debian Host as `ops` for read-only looks ([safety.md](services/hermes/safety.md#the-look-tool)) |
| `HERMES_OPS_OPNSENSE_KEY` / `_SECRET` (`ops` user) | Bitwarden | Semaphore tasks | Change OPNsense over its API, for ops' live fixes |
| `SEMAPHORE_API_TOKEN` | Bitwarden → GitHub secret, by `tfe-admin` | deploy workflow | Start and poll Semaphore tasks |
| `RENOVATE_MERGE_TOKEN` | Bitwarden → GitHub secret, by `tfe-admin` | merge-renovate workflow | Merge Renovate PRs ([automation.md](automation.md#merge-from-the-app-githubworkflowsmerge-renovateyaml)) |
| `HERMES_GITHUB_ACTIONS_TOKEN` | Bitwarden → default's and ops' `.env` in the hermes container | hermes | Read Actions, issues and PRs of the user's repos, and start their workflows, such as merge-renovate ([safety.md](services/hermes/safety.md#merging-from-the-app)) |
| `TS_OAUTH_CLIENT_ID` / `TS_OAUTH_SECRET` (`tag:ci`) | created by the `tailscale` stack → GitHub secrets, by `tfe-admin` | deploy workflow | Join the tailnet; reach only `vps:443` |
| `TAILSCALE_TERRAFORM_OAUTH_CLIENT_ID` / `_SECRET` | Bitwarden → `tailscale` workspace env, by `tfe-admin` | `tailscale` stack | Write the policy and split DNS, create the CI client |
| `CLOUDFLARE_API_TOKEN` | Bitwarden → `cloudflare` workspace env, by `tfe-admin`; also read by traefik | `cloudflare` stack, traefik | Edit DNS; DNS-01 for the wildcard cert |
| `TFC_API_TOKEN` (user token) | Bitwarden | `just tf::init` / `just tf::apply` | Reach TFC state and manage workspaces |
| GitHub token | `gh auth token` on the laptop | `tfe-admin` | Write GitHub Actions secrets |
| HCP Terraform GitHub App | installed on `subbeh`, plus your user's GitHub App OAuth token | TFC | Run VCS workspaces, post plan checks |
| Mend Renovate GitHub App | installed on `subbeh` | Renovate | Open and merge PRs |

The one-time steps that create these are in [runbooks/manual-setup.md](runbooks/manual-setup.md).
