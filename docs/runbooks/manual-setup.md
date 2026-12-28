---
covers:
  - ansible/services/semaphore.yaml
  - ansible/services/homepage.yaml
  - ansible/services/calibre-web-automated.yaml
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
- [x] `RENOVATE_MERGE_TOKEN`: a fine-grained GitHub token for this repo only with Contents: write, for the merge-renovate workflow ([automation.md](../automation.md#merge-from-the-app-githubworkflowsmerge-renovateyaml)). Then run `just tf::apply tfe-admin`.
- [x] `SEMAPHORE_SSH_PUBLIC_KEY`: the public half of the SSH key in Semaphore's Key Store, which `playbooks/hosts.yaml` authorizes on every Debian Host.
- [x] `OPS_SSH_KEY` / `OPS_SSH_PUBLIC_KEY`: a new SSH key item `home-ops-ro-ssh-key` (ed25519), mapped as `[home-ops-ro-ssh-key, ssh, private]` and `[home-ops-ro-ssh-key, ssh, public]`, for ops' read-only looks ([safety.md](../services/hermes/safety.md#the-look-tool)). Then run `playbooks/hosts.yaml` and Deploy hermes.

## Tailscale

- [x] Seed `terraform/tailscale/policy.hujson` from the admin console's policy (only when the tailnet existed before this repo managed it).
- [x] OAuth client for Terraform: Settings → OAuth clients → Generate, scopes **Policy File: Write**, **OAuth Keys: Write** and **Auth Keys: Write** with tag `tag:ci`. The `tailscale` stack creates the CI client, and an OAuth client can only grant scopes and tags it holds itself (otherwise: `actor cannot set scopes (403)`). `tag:ci` only exists once the policy is applied, so on a fresh tailnet apply the policy first, then add Auth Keys.
- [ ] Give that OAuth client **DNS: Write** too, for the split DNS in `terraform/tailscale/main.tf`; without it the `tailscale` run fails with a 403. If the console won't edit a client's scopes, generate a new one with all four and replace `TAILSCALE_TERRAFORM_OAUTH_CLIENT_ID` / `_SECRET` in Bitwarden, then `just tf::apply tfe-admin`.

## gl-router-home

Lets a device on main reach the tailnet without running Tailscale itself: the router masquerades its traffic onto the router's own tailnet address, which the policy's `autogroup:member` rule already covers. Home only: away from main, that device has no tailnet.

- [x] LuCI (admin UI → System → Advanced Settings → LuCI) → Network → Firewall: on the Tailscale zone tick **Masquerading** and set Forward to accept; on the `lan` zone add the Tailscale zone to "Allow forward to destination zones". Masquerading doesn't stick: it was found unticked after the router dropped the tailnet overnight, and turning Tailscale off and on in the GL.iNet UI also resets it. When a device on main can't reach a tailnet IP, check it first; Syncthing then reconnects once the device is paused and resumed, or after its retry backoff.
- [x] Make the masquerading stick with a rule of its own, outside the zone setting the GL.iNet's Tailscale app resets. The firmware runs fw3 (iptables). Over SSH (`ssh router`):
  - `/etc/firewall.tailscale_masq` (mode 755) holds `iptables -t nat -C POSTROUTING -o tailscale0 -j MASQUERADE 2>/dev/null || iptables -t nat -A POSTROUTING -o tailscale0 -j MASQUERADE`; the `-C` keeps a reload from adding it twice.
  - `uci set firewall.tailscale_masq=include`, with `.type=script`, `.path=/etc/firewall.tailscale_masq` and `.reload=1`, then `uci commit firewall`. `reload=1` reruns it on every firewall reload; the stock `/etc/firewall.user` include lacks it.
  - Add `/etc/firewall.tailscale_masq` to `/etc/sysupgrade.conf` so a firmware upgrade keeps it, then `/etc/init.d/firewall reload`.

  Check: `uci set firewall.tailscale0.masq=0`, commit and reload, and a device on main still pings the vps tailnet IP; set it back to `1` afterwards, as a second layer.
- [x] GL.iNet UI → Applications → Tailscale: advertise `192.168.11.0/24`, as `tailnet_routes.gl-router-home` in `ansible/group_vars/all/network.yaml` says. It's the out-of-band path to jetkvm. The policy's `autoApprovers` approve it, but only on its first advertisement: a route already pending needs approving in the admin console (⋯ → Edit route settings).
- [x] Admin console → Machines → gl-router-home → ⋯ → Disable key expiry, or the router and every device behind it drop off the tailnet when the node key expires.
- [x] Syncthing on such a device: the VPS device's Addresses are `tcp://<vps tailnet IP>:22000, dynamic`, with the IP from `networks.tailnet.addresses.vps` in `ansible/group_vars/all/network.yaml`. The VPS can't dial back through the router, so the device always connects out. MagicDNS names don't resolve there; use the `sbbh.cloud` names or tailnet IPs.

## gl-router-travel

A GL-MT3000 travel router that puts its Wi-Fi clients (ST-Travel, ST-Travel-5G) on the tailnet anywhere, so the Kobo reaches calibre-web-automated away from home. It joins any Wi-Fi in Repeater mode and masquerades its clients onto its own tailnet address; its routes table picks up OPNsense's `10.11.0.0/16` subnet route, so they reach Hosts by their `10.11.x.x` IPs. Its LAN is `192.168.111.0/24`, clear of the tailnet's subnet routes.

- [x] Firmware v4.9 or newer, for the IP Masquerading toggle.
- [x] GL.iNet UI → Applications → Tailscale: log in, turn on IP Masquerading. A ProtonVPN WireGuard client with its kill switch on runs alongside it: tailnet routes go through Tailscale, the clients' other traffic through ProtonVPN. Rename the node to `gl-router-travel` and disable its key expiry in the admin console.
- [x] Make the masquerading stick: the toggle alone doesn't. On a Tailscale off/on, `gl_tailscale` sets the zone's masq while `/etc/firewall.tailscale.sh` is still recreating the zone in the background, so the zone comes back without it. Install the same rule as gl-router-home (above): `/etc/firewall.tailscale_masq`, its `uci` include with `reload=1`, and its `/etc/sysupgrade.conf` entry.

  Check: with the client's own Tailscale off, a client on its Wi-Fi gets 200 from `http://10.11.20.32:8083/login`, after a Tailscale off/on in the UI and after a reboot.
- [x] Turn Tailscale back on at boot. On a Wi-Fi with a login page, the GL.iNet UI's **Login Mode for Public Hotspots** turns off Tailscale, its masquerading, AdGuard Home and custom DNS until the login is done, but keeps the old settings only in memory: a reboot or power cut in that mode leaves them off for good, and the Kobo says there is no internet access. In `/etc/rc.local` (kept on a firmware upgrade), before `exit 0`:

  ```sh
  if [ "$(uci -q get tailscale.settings.enabled)" != 1 ]; then
      uci set tailscale.settings.enabled=1
      uci set tailscale.settings.masq=1
      uci commit tailscale
      /usr/bin/gl_tailscale restart &
  fi
  ```

  Turning Tailscale off in the UI therefore lasts only until the next reboot. AdGuard Home and custom DNS aren't restored; turn those back on in the UI.

  Check: `uci set tailscale.settings.enabled=0`, `uci commit tailscale` and reboot; the router comes back online in `tailscale status`.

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
- [ ] Template `hosts-update`: playbook `ansible/playbooks/hosts-update.yaml`, Ansible prompts: Limit, and **Skip Galaxy install** ticked, since it needs no collections. No schedule. `playbooks/hosts.yaml` authorizes the SSH key on every Debian Host from `SEMAPHORE_SSH_PUBLIC_KEY`. Hermes's `ops` Profile starts it by this name, and refuses while Limit isn't ticked.
- [ ] Template `host-fix`: playbook `ansible/playbooks/host-fix.yaml`, no Ansible prompts, **Skip Galaxy install** ticked, no schedule. Survey variables, none required: `fix_host` (String), `fix_command` (Text), `fix_ref` (String). Hermes's `ops` Profile starts it by this name.
- [x] OPNsense user for those fixes: on OPNsense, System → Access → Users → Add `ops` with a scrambled password, login shell `/usr/sbin/nologin` and group `admins`; then its API key. The key → `HERMES_OPS_OPNSENSE_KEY`, the secret → `HERMES_OPS_OPNSENSE_SECRET` in `.bws.yaml`, in a project the `semaphore` machine account can read. Its changes then show under `ops` in System → Configuration → History.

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

## Homepage

Keys for the dashboard's widgets, read on homepage's Deploy. The Proxmox and OPNsense ones belong to a read-only `monitoring` user, so other monitoring can reuse them. Each goes in `.bws.yaml`; the header of `ansible/services/homepage.yaml` says which widget uses which.

- [ ] Proxmox (either node; the cluster shares it): Datacenter → Permissions → Users → Add `monitoring@pve`; Permissions → Add → User Permission, path `/`, role **PVEAuditor**; API Tokens → Add for `monitoring@pve`, ID `monitoring`, Privilege Separation off. `monitoring@pve!monitoring` → `HOMEPAGE_PVE_TOKEN_ID`, the secret → `HOMEPAGE_PVE_TOKEN_SECRET`.
- [ ] OPNsense: System → Access → Users → Add `monitoring` with a scrambled password and only **Diagnostics: System Activity** and **Status: Traffic Graph** (Reporting: Traffic) as privileges; then its API key. The key → `HOMEPAGE_OPNSENSE_KEY`, the secret → `HOMEPAGE_OPNSENSE_SECRET`.
- [ ] qBittorrent: Options → WebUI → Authentication → API Key → `QBITTORRENT_API_KEY`.
- [ ] SABnzbd: Config → General → API Key → `SABNZBD_API_KEY`.
- [ ] Audiobookshelf: Settings → Users → an admin → API token → `AUDIOBOOKSHELF_API_KEY`.
- [ ] calibre-web-automated: Admin → Add new user `homepage`, with no rights beyond reading → its password in `HOMEPAGE_CWA_PASSWORD`.
- [ ] Run `ansible/playbooks/hosts.yaml` (laptop, `--check --diff` first) so every Host serves Glances, then Deploy homepage.

## Kobo

Wireless book sync from calibre-web-automated's Kobo sync, without Kobo Stack. The Kobo uses nas-media's IP and published port, because `svc.sbbh.cloud` names don't resolve for a device without Tailscale. On main it reaches nas-media through gl-router-home, away from home through gl-router-travel (both above). [Upstream wiki](https://github.com/crocodilestick/Calibre-Web-Automated/wiki/Kobo-Integration-&-Sync).

- [x] Open calibre-web-automated at `http://10.11.20.32:8083`, so the generated URL uses that address. Admin → Basic Configuration → enable Kobo sync, Server External Port `8083`, and leave **Proxy unknown requests to Kobo Store** off (the Kobo can hang at "Checking for updates" with it on).
- [x] User Settings → Generate Kobo Auth URL.
- [x] Kobo over USB: in `.kobo/Kobo/Kobo eReader.conf`, under `[OneStoreServices]`, set `api_endpoint=` to that URL. Leave `reading_services_host` alone (changing it broke sync on a Clara BW). Eject and restart.
- [x] From the Kobo's browser, `http://10.11.20.32:8083/kobo/<token>/v1/initialization` returns JSON. Then Sync.

Signing in to a Kobo account or a factory reset can rewrite `api_endpoint`: when sync stops, check it over USB first.

The Kobo leaves the port out of its Host header, so Init hands it `oauth_host` and `reading_services_host` on port 80 ([upstream issue](https://github.com/crocodilestick/Calibre-Web-Automated/issues/1670)). Sync works until the token CWA issued expires, an hour later, then shows "Sync Failed" after Init with no library sync in CWA's log. calibre-web-automated therefore also publishes port 80 on nas-media; keep it until that issue is fixed.

## Moving from the archive

One-offs done when `v2` replaced the Kubernetes repo; listed so nothing is left behind.

- [x] `v2` force-pushed over `main` (identical to `archive` at the time); `archive` and `archive_main` keep the old history.
- [x] TFC: legacy projects, workspaces and variables deleted.
- [x] GitHub: archive-only Actions secrets (`BOT_APP_*`, `CLOUDFLARE_*`) deleted, stale self-hosted-runner Renovate run gone.
- [x] Old Renovate dashboard issue closed.
