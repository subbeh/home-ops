---
covers:
  - terraform/cloudflare/records.auto.tfvars
---
# Rebuild the VPS

Draft. Facts that aren't in this repo are marked TODO.

> TODO(you): VPS provider, plan and region; how it's ordered or reinstalled.

## 1. Base system

> TODO(you): OS image (the inventory says `debian`, ADR 0001 says Ubuntu), SSH key for `root`, firewall rules. Package updates come from the hosts-update playbook ([deploy.md](deploy.md#host-updates)), not unattended upgrades.

- Install Docker and the Docker Python SDK. The role only checks for them, through its preflight, and never installs them.
  > TODO(you): the exact install steps used.
- Add a 2 GB swapfile. Without it Hermes's code keeps getting evicted from the page cache and its gateway stalls ([safety.md](../services/hermes/safety.md#gateway-stalls)):

  ```sh
  fallocate -l 2G /swapfile && chmod 600 /swapfile && mkswap /swapfile && swapon /swapfile
  echo '/swapfile none swap sw 0 0' >> /etc/fstab
  printf 'vm.swappiness = 100\n' > /etc/sysctl.d/91-swap.conf && sysctl -p /etc/sysctl.d/91-swap.conf
  ```
- The journal cap comes from the hosts playbook ([deploy.md](deploy.md#host-packages)); run it once the tailnet is up (section 2).

## 2. Tailnet

- Install Tailscale and join the tailnet as `vps`.
  > TODO(you): auth key or interactive login, tags, key expiry.
- `sudo tailscale set --accept-routes`: Gatus pings the home Networks over the `tailnet_routes`, and Linux ignores subnet routes without it.
- The tailnet IP is written once, in `ansible/group_vars/all/network.yaml` (`networks.tailnet.addresses.vps`); the `cloudflare` and `tailscale` stacks read it from there. Either restore the old IP on the new node in the Tailscale admin console, or set the new one in `network.yaml`.
- Check access from the laptop: `just ansible::playbook test-connection --limit vps`.

## 3. Data

1. Write restic's SSH setup only (its key is excluded from backups):

   ```sh
   just ansible::playbook services --tags restic,files --limit vps
   ```

2. Restore `/opt/data` as in [restore-backup.md](restore-backup.md), restoring everything (`--include /data`), before any Service starts.

## 4. Services

```sh
just ansible::playbook services --tags all --limit vps --check --diff
just ansible::playbook services --tags all --limit vps
```

## 5. One-time setup

- **Semaphore**: see [manual-setup.md](manual-setup.md). If `/opt/data/semaphore` was restored, its Key Store decrypts with the same `SEMAPHORE_ACCESS_KEY_ENCRYPTION` and nothing needs doing. Otherwise follow the setup at the top of `ansible/services/semaphore.yaml`. Either way, the SSH key in its Key Store must be in the new `root`'s `authorized_keys`.
- **aven**: only on a fresh database. Run the setup at the top of `ansible/services/aven.yaml`.
- Watch Gatus for the next hourly `restic-backup-vps` heartbeat.
