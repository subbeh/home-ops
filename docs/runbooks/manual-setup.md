---
covers:
  - ansible/services/semaphore.yaml
  - terraform/tfe-admin/main.tf
  - terraform/tailscale/main.tf
  - .github/workflows/deploy.yaml
---
# Manual setup

Everything that can't live in this repo: clicks in web consoles, values that are created once, and their order. Do these after a rebuild, or when a credential is lost. Checked items are done on the current setup.

## Laptop

- [x] `~/.ssh/config` matches the inventory's `ansible_host`: `Host vps vps.sbbh.cloud vps.tailnet-7233.ts.net`, with the home-ops key and `User root`.
- [x] `BWS_ACCESS_TOKEN` in `.env`, from the laptop's Bitwarden machine account.

## Bitwarden

Secrets reach Secrets Manager through `.bws.yaml`: each key points at a vault item field, and the dotfiles sync (`.matescripts/70-bws-sync.sh`) copies it over. For every secret below, create the vault item field, add the key to `.bws.yaml`, and run the sync.

- [x] `SEMAPHORE_ADMIN_PASSWORD`
- [x] `SEMAPHORE_ACCESS_KEY_ENCRYPTION`: `head -c32 /dev/urandom | base64` (44 characters). Never change it once Semaphore holds keys: its Key Store becomes unreadable.
- [x] `SEMAPHORE_BWS_ACCESS_TOKEN`: Secrets Manager → Machine accounts → New (`semaphore`) → Projects: Can read on the Service secrets → Access tokens → Create.
- [x] `TAILSCALE_TERRAFORM_OAUTH_CLIENT_ID` / `_SECRET`: see Tailscale below.
- [x] `SEMAPHORE_API_TOKEN`: see Semaphore below.
- [x] `SEMAPHORE_SSH_PUBLIC_KEY`: the public half of the SSH key in Semaphore's Key Store, which `playbooks/hosts.yaml` authorizes on every Debian Host.

## Tailscale

- [x] Seed `terraform/tailscale/policy.hujson` from the admin console's policy (only when the tailnet existed before this repo managed it).
- [x] OAuth client for Terraform: Settings → OAuth clients → Generate, scopes **Policy File: Write**, **OAuth Keys: Write** and **Auth Keys: Write** with tag `tag:ci`. The `tailscale` stack creates the CI client, and an OAuth client can only grant scopes and tags it holds itself (otherwise: `actor cannot set scopes (403)`). `tag:ci` only exists once the policy is applied, so on a fresh tailnet apply the policy first, then add Auth Keys.
- [ ] Give that OAuth client **DNS: Write** too, for the split DNS in `terraform/tailscale/main.tf`; without it the `tailscale` run fails with a 403. If the console won't edit a client's scopes, generate a new one with all four and replace `TAILSCALE_TERRAFORM_OAUTH_CLIENT_ID` / `_SECRET` in Bitwarden, then `just tf::apply tfe-admin`.

## gl-router-home

Lets a device on main reach the tailnet without running Tailscale itself: the router masquerades its traffic onto the router's own tailnet address, which the policy's `autogroup:member` rule already covers. Home only: away from main, that device has no tailnet.

- [x] LuCI (admin UI → System → Advanced Settings → LuCI) → Network → Firewall: on the Tailscale zone tick **Masquerading** and set Forward to accept; on the `lan` zone add the Tailscale zone to "Allow forward to destination zones". Masquerading doesn't stick: it was found unticked after the router dropped the tailnet overnight, and turning Tailscale off and on in the GL.iNet UI also resets it. When a device on main can't reach a tailnet IP, check it first; Syncthing then reconnects once the device is paused and resumed, or after its retry backoff.
- [ ] Make the masquerading stick with a rule of its own, outside the zone setting the GL.iNet's Tailscale script resets. Over SSH (`root@192.168.11.1`), `[ -x /sbin/fw4 ] && echo fw4 || echo fw3` says which firewall the firmware runs:
  - fw4 (nftables): write `/etc/nftables.d/50-tailscale-masq.nft` holding `chain ts_masq { type nat hook postrouting priority srcnat; oifname "tailscale0" masquerade }`. fw4 includes every file there in its table on each reload.
  - fw3 (iptables): append `iptables -t nat -C POSTROUTING -o tailscale0 -j MASQUERADE 2>/dev/null || iptables -t nat -A POSTROUTING -o tailscale0 -j MASQUERADE` to `/etc/firewall.user`, which runs on each reload while `/etc/config/firewall` keeps its `config include` for it. The `-C` keeps a reload from adding it twice.

  Then add that file's path to `/etc/sysupgrade.conf` so a firmware upgrade keeps it, and `/etc/init.d/firewall restart`. Check: untick Masquerading on the Tailscale zone, Save & Apply, and a device on main still pings the vps tailnet IP; tick it again afterwards, as a second layer.
- [x] GL.iNet UI → Applications → Tailscale: advertise `192.168.11.0/24`, as `tailnet_routes.gl-router-home` in `ansible/group_vars/all/network.yaml` says. It's the out-of-band path to jetkvm. The policy's `autoApprovers` approve it, but only on its first advertisement: a route already pending needs approving in the admin console (⋯ → Edit route settings).
- [x] Admin console → Machines → gl-router-home → ⋯ → Disable key expiry, or the router and every device behind it drop off the tailnet when the node key expires.
- [x] Syncthing on such a device: the VPS device's Addresses are `tcp://<vps tailnet IP>:22000, dynamic`, with the IP from `networks.tailnet.addresses.vps` in `ansible/group_vars/all/network.yaml`. The VPS can't dial back through the router, so the device always connects out. MagicDNS names don't resolve there; use the `sbbh.cloud` names or tailnet IPs.

## Semaphore

After `just ansible::playbook services --tags semaphore`, at `https://semaphore.vps.sbbh.cloud` (login `admin`, `SEMAPHORE_ADMIN_PASSWORD`). The same steps are at the top of `ansible/services/semaphore.yaml`.

- [x] Project settings: max parallel tasks 1.
- [x] Key Store: an SSH key whose public half is in root's `authorized_keys` on the VPS.
- [x] Repository: `https://github.com/subbeh/home-ops.git`, branch `main`.
- [x] Inventory: File, `ansible/inventory.yml`, **User Credentials**: the SSH key. Without it the task can't log in.
- [x] Variable group: an empty one.
- [x] Template `services`: playbook `ansible/playbooks/services.yaml`, Ansible prompts: Tags. Its project and template IDs are in `.github/workflows/deploy.yaml`.
- [x] API token (User → Tokens) → `SEMAPHORE_API_TOKEN` in `.bws.yaml`.
- [x] User `hermes-ops` (Users), in the project's Team as **Task Runner**, so hermes's `ops` Profile can read and start tasks but not change the project. Log in as it: API token (User → Tokens) → `HERMES_OPS_SEMAPHORE_TOKEN` in `.bws.yaml`.
- [x] Template `hosts-update`: playbook `ansible/playbooks/hosts-update.yaml`, Ansible prompts: Limit. No schedule. `playbooks/hosts.yaml` authorizes the SSH key on every Debian Host from `SEMAPHORE_SSH_PUBLIC_KEY`.

## Terraform Cloud

Org `sbbh-cloud`.

- [x] Install the HCP Terraform GitHub App (https://github.com/apps/terraform-cloud) on the personal account `subbeh`, only `home-ops`.
- [x] User Settings → Tokens → GitHub App OAuth Token: create and authorize it. No organization grants needed. `tfe-admin` finds the installation by name through it.
- [x] User API token (User Settings → Tokens) → `TFC_API_TOKEN` in `.bws.yaml`. No `terraform login`: the `just tf::` recipes export it for Terraform and the tfe provider.
- [x] `just tf::init tfe-admin` (creates the `tfe-admin` workspace).
- [x] `tfe-admin` workspace → Settings → General → Execution Mode: **Local**.
- [x] `just tf::apply tfe-admin`: creates the `cloudflare` and `tailscale` workspaces and `SEMAPHORE_API_TOKEN` in GitHub.
- [x] `tailscale` workspace: start a run (workspaces don't run on creation) and **Confirm** it. Adds `tag:ci` and creates the CI client.
- [x] `just tf::apply tfe-admin` again: copies the CI client into GitHub as `TS_OAUTH_CLIENT_ID` / `TS_OAUTH_SECRET`.
- [x] `cloudflare` workspace: start a run; it imports the existing wildcard record (only when the record predates the workspace: add an `import` block for it, then remove it after the apply).
- [x] Delete the laptop's old local `terraform/cloudflare/terraform.tfstate`.

## GitHub

- [x] Repo Settings → General → **Allow auto-merge** (Renovate's PR automerge uses it) and **Automatically delete head branches**.
- [x] Secrets: nothing by hand. `tfe-admin` writes all three the deploy workflow needs.

## Renovate

- [x] Install the Mend Renovate GitHub App (https://github.com/apps/renovate): plan **Renovate Only** (the other one is the paid Mend platform), **Only select repositories** → `home-ops`, mode **Scan and Alert** (Scan Only is silent: no PRs).
- [x] Merge the "pin dependencies" PR. It Auto-deploys every Service it touches; deploy Semaphore by hand afterwards for its pin to take effect.

## Moving from the archive

One-offs done when `v2` replaced the Kubernetes repo; listed so nothing is left behind.

- [x] `v2` force-pushed over `main` (identical to `archive` at the time); `archive` and `archive_main` keep the old history.
- [x] TFC: legacy projects, workspaces and variables deleted.
- [x] GitHub: archive-only Actions secrets (`BOT_APP_*`, `CLOUDFLARE_*`) deleted, stale self-hosted-runner Renovate run gone.
- [x] Old Renovate dashboard issue closed.
