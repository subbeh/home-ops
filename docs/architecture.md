---
covers:
  - ansible/group_vars/all/services.yaml
  - ansible/roles/services/tasks/main.yaml
  - ansible/roles/services/tasks/gatus.yaml
  - ansible/services/traefik.yaml
  - ansible/services/restic.yaml
  - ansible/services/backrest.yaml
  - ansible/services/gatus.yaml
  - ansible/services/homepage.yaml
  - terraform/cloudflare/main.tf
  - terraform/cloudflare/records.auto.tfvars
  - terraform/tailscale/main.tf
  - terraform/tailscale/policy.hujson
---
# Architecture

## Hosts

Services run on `vps` and, at home, on the Docker LXCs `nas-svc` and `nas-media` (on pve-nas) and `nuc-svc` (on pve-nuc); see [hosts.md](hosts.md). The inventory groups Hosts by location (`remote`, `local`), OS (`debian`) and function (`pve`, `vm`, `k8s`). `pve` holds the Proxmox Hosts; `vm` and `k8s` are empty placeholders. Services are assigned to individual Hosts only, through `services:` in host vars.

## Network, DNS and TLS

Everything is reachable only over the tailnet, and also from the clients Network: home Services directly, and the tailnet through OPNsense, which masquerades clients onto its own tailnet address.

- **Traefik** publishes `:80` and `:443` on the VPS's tailnet address only, and redirects HTTP to HTTPS. Containers opt in with the `traefik.enable` label. A Service's hostname defaults to `<container name>.<services_domain>`; a `traefik.http.routers.<name>.rule` label overrides it (opengym → `gym.`). Traefik's own dashboard is served at `traefik.<services_domain>`. Backends that serve only HTTPS with a self-signed cert (unifi) set `loadbalancer.server.scheme: https` and reference Traefik's `skip-verify@file` serversTransport, defined in its file-provider config.
- **DNS**: every record lives in the `records` map in `terraform/cloudflare/records.auto.tfvars`, except the DNS-only wildcard `*.vps.sbbh.cloud` → the VPS's tailnet IP, which `terraform/cloudflare/main.tf` adds. The names resolve publicly, but the IP only connects from the tailnet.
- **Home names**: `home.sbbh.cloud` (Hosts) and `svc.sbbh.cloud` (the home ingress) have no public records. Tailscale split DNS (`terraform/tailscale/main.tf`) sends both to OPNsense's Unbound on its servers address (`10.11.20.1`), reached over its subnet route, so they resolve on any tailnet device that accepts routes, at home or away. The bare `home.sbbh.cloud` is an Unbound override to the vps's tailnet address, for homepage; a public record there would be dropped by Unbound's rebind check.
- **TLS**: a wildcard Let's Encrypt cert through a Cloudflare DNS-01 challenge, so nothing has to be reachable from the internet.
- **Home ingress**: Services on `local` Hosts are served at `https://<service>.<ingress_domain>` (`svc.sbbh.cloud`) by HAProxy on OPNsense, not by Traefik. A Service opts in with `ingress: {port: N}`, the port it publishes on its Host. `aliases: [<name>]` adds more names for it, unique across routes (copyparty is also `files.svc.sbbh.cloud`). `network: <network>` routes to the Service's own address on that Network instead of its Host's (qbittorrent, on vpn). `ingress_extra_routes` (`group_vars/all/services.yaml`) adds routes that aren't Services: `pve.svc.sbbh.cloud` is the Proxmox UI, on pve-nuc with pve-nas as its backup. `cockpit.svc.sbbh.cloud` is Cockpit, on pve-nas only. `ansible/playbooks/opnsense.yaml` generates the routes (the `ingress_routes` filter), the `*.svc.sbbh.cloud` Unbound override and a wildcard cert through the same Cloudflare DNS-01 challenge; see [runbooks/opnsense.md](runbooks/opnsense.md#home-ingress). There's no public record.
- **ProtonVPN**: containers on the `vpn` Network reach the internet only through a ProtonVPN tunnel on OPNsense, which also forwards Proton's port to qbittorrent; see [runbooks/opnsense.md](runbooks/opnsense.md#protonvpn).
- **Private Services**: a Service whose file must stay out of the public repo is `ansible/services/<name>.private.yaml`, gitignored, so it exists only in the main checkout. Its name and Assignment stay in `inventory.yml`, and its name in `services_private`, so the services role skips it where the file is missing (Semaphore, CI, worktrees). `just docs` ignores private files and Gatus gets no check for them; deploy them from the main checkout only.
- **iperf3**: each box serves iperf3 on `5201` for throughput tests: the vps and the Proxmox nodes (not their LXC guests, which share the node's NIC) on their servers address (the vps on its tailnet address) through `playbooks/hosts.yaml`, OPNsense through os-iperf ([runbooks/opnsense.md](runbooks/opnsense.md#iperf3)). From the tailnet, the home Hosts are reached over OPNsense's subnet route.
- `network_mode: host` containers (syncthing) are reached at `host.docker.internal`. aven also publishes its port on the tailnet address for sync clients.
- **Tailnet policy** (`terraform/tailscale/policy.hujson`, owned in full by Terraform): members reach everything; `tag:ci` (the ephemeral Auto-deploy node) reaches only `vps:443`. `autoApprovers` approve the subnet routes in `tailnet_routes` and the exit node, for admins. The policy `tests` enforce the `tag:ci` limit and that the VPS can ping each routed Network, on every plan.

The VPS's tailnet IP is written once, in `ansible/group_vars/all/network.yaml` (`networks.tailnet.addresses.vps`). The `cloudflare` stack reads it for the wildcard and the `tailscale` stack templates it, and `tailnet_routes`, into `policy.hujson`, and both workspaces run on a change to that file.

## Secrets

Bitwarden Secrets Manager is the only place secrets live.

- **Adding one**: put it in `.bws.yaml` (gitignored). The dotfiles bws sync creates it in Secrets Manager, so there's no `bws secret create` to run.
- **Ansible**: the services role runs `bws secret list` on the controller once per run (retried, since the Bitwarden API fails now and then) and exposes every secret the `BWS_ACCESS_TOKEN` can read as `bws_secrets.<KEY>`. Services that reference secrets set `no_log: true`, which also hides their diffs.
- **Terraform**: `terraform/tfe-admin` copies the secrets each workspace needs into sensitive TFC env vars, and the deploy and merge-renovate workflows' into GitHub Actions secrets.
- **Tokens**: the laptop's `BWS_ACCESS_TOKEN` comes from `.env`, which mise loads. Semaphore uses its own machine account.

## Data

Each Service keeps its state in `/opt/data/<service>` (`services_data_dir`), owned by the `apps` user (2000:2000). The role creates that directory for any Service with files or containers. The laptop's workspace, synced by syncthing, sits outside it in `/opt/workspace` (`services_workspace_dir`), also owned by `apps`, so any Service can mount it. Syncthing mounts it at its old path inside its data dir. Every container joins the `services` bridge network, unless it sets its own `network_mode`, and gets the shared defaults from `services_container_defaults`. Each Deploy pulls images and recreates containers, then removes every image of the Host's Services' repositories that no container uses, so replaced versions don't fill the disk.

## Backups

restic runs on the vps, nas-svc, nas-media and nuc-svc (`ansible/services/restic.yaml`). Every hour, on the hour, each backs up all of its `/opt/data`, plus `/opt/workspace` where syncthing runs (the vps), to its own repository, `sftp:storagebox:<host>`. Every repository has the same password. All the repositories sit on one dedicated Hetzner Storage Box sub-account, reached over SFTP with one SSH key. At :15 each Host also backs up to a second repository of its own on pve-nas, `sftp:nas:/<host>`, with the same SSH key: the pve playbook gives pve-nas a `restic` user, limited to SFTP and chrooted to `/data/hdd0/backups/restic` (`restic_sftp` in `ansible/host_vars/pve-nas.yaml`); `/data/hdd0/backups` is NFS-exported to clients only, so no servers Host can reach the repositories past the chroot, and the vps reaches it over the tailnet route. Each backup excludes restic's own SSH key. SSH keepalives drop a stalled SFTP session within about 2 minutes, so a hung connection fails that run instead of blocking the next ones. pve-nas's data pools and the Proxmox Hosts themselves are not backed up.

- **SQLite**: at :55 a root cron on the Host writes a consistent copy of every SQLite db under `/opt/data` to `/opt/data/restic/sqlite`, since a plain file copy can tear a db in WAL mode. Its own Gatus heartbeat alerts when a copy fails; restoring one: [runbooks/restore-backup.md](runbooks/restore-backup.md#restore-a-sqlite-db).
- **Retention**: forget runs after every backup, treats all snapshots as one group (the container's hostname changes on every recreate), and keeps 12 hourly, 7 daily, 4 weekly and 6 monthly snapshots.
- **Prune**: daily at 04:30, in its own container. The pve-nas repository prunes right after each forget instead, since that's cheap on a local disk.
- **Check**: on the 1st and 16th, reading 5% of the data, in its own container: 05:30 for the Storage Box, 06:30 for pve-nas.

Forget, prune and check need an exclusive lock, so prune and check start at :30, clear of the backup. An SFTP session that drops mid-run leaves its lock behind, so each backup first runs `restic unlock`, which removes only stale locks. Restoring: [runbooks/restore-backup.md](runbooks/restore-backup.md).

Backrest (`ansible/services/backrest.yaml`) is a web UI over the vps's Storage Box repository, for browsing snapshots and downloading files. It only views: its prune, check and auto-unlock are off, so resticker alone backs up and cleans up the repository.

## Monitoring

Gatus (`ansible/services/gatus.yaml`) pings Tailscale DNS and the two home routers, pings every address on a routed home Network over the tailnet routes (from `network.yaml`, skipping any marked `monitor: false`), and checks every Service's URL through Traefik, so DNS, TLS and routing are covered too. It is also the dead-man's switch for backups: `backups.yaml` holds a `restic-backup-<host>`, a `restic-nas-backup-<host>` and a `sqlite-copies-<host>` external endpoint for each Host restic is assigned to. restic and the SQLite copies report to them after every run, and Gatus alerts if no report arrives within the heartbeat interval. A failed forget counts as a failed backup run there. The checks and the Storage Box prune report to `restic-check-<host>`, `restic-nas-check-<host>` and `restic-prune-<host>`, which alert on the first failure. They have no heartbeat, since a Gatus restart resets its timer. Instead, a `<job>-overdue-<host>` endpoint for each reads Gatus's own stored history and alerts when no run succeeded in 30 days (checks) or 7 days (prune). On a new restic Host these stay red until the first successful run. A new restic Host needs a Deploy of gatus. On the vps a root cron also pushes root disk use every 15 min to `disk/disk-vps` (`tasks/gatus-disk.yaml`), failing above `gatus_disk_threshold` (85%), so a filling disk alerts and so do stopped pushes. The home Hosts reach `status.vps.sbbh.cloud` through OPNsense: an Unbound override answers it with the vps's tailnet address, and a pass rule and a source NAT send the servers Network's traffic to it over the tailnet ([runbooks/opnsense.md](runbooks/opnsense.md)). Alerts go to Pushover.

A Service declares its own checks under a `gatus:` key (Gatus `endpoints` and `external-endpoints`). Its Deploy writes them to `/opt/data/gatus/config/services/<service>.yaml`, and Gatus merges every file in `/opt/data/gatus/config` and reloads on change. Endpoints without their own `alerts` alert to Pushover. Dropping the key removes the file on the Service's next Deploy. This only works for Services on Gatus's Host, the vps. Home Services behind the ingress get a generated check instead: `ingress.yaml` holds one HTTPS endpoint per committed route, resolved through OPNsense's Unbound on its tailnet address, so a new route needs a Deploy of gatus.

Homepage (`ansible/services/homepage.yaml`, at `home.sbbh.cloud` and `home.vps.sbbh.cloud`, the first with a Let's Encrypt cert of its own) is the dashboard: a tile per Service with a URL, generated on its Deploy from the home ingress routes and the Traefik routers, the same URLs `just docs` lists, plus Proxmox and OPNsense. Private Services get none. A Service's optional `homepage:` key sets its group (default Tools), icon (default `<name>.png` from dashboard-icons) and widget, whose keys come from Secrets Manager. The widgets reach home apps through HAProxy on OPNsense over the tailnet route, as Gatus does, and each Debian Host's Glances (`playbooks/hosts.yaml`) for CPU, memory and root disk. A new Service gets its tile on the next Deploy of homepage.
