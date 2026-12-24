---
covers:
  - ansible/services/docker-socket-proxy.yaml
  - terraform/cloudflare/records.auto.tfvars
---
# Rebuild the VPS

The steps are for an OVH VPS-2 in Sydney (4 vCores, 8 GB, 75 GB) with Ubuntu 26.04 x86_64.

## 1. Base system

1. Order the VPS with plain Ubuntu 26.04. OVH mails a temporary password for the user `ubuntu`; root login is off.
2. Log in as `ubuntu` once to replace that password, then give root the home-ops key, from the laptop:

   ```sh
   ssh -o ControlPath=none ubuntu@<public IP>
   ssh-keygen -y -f ~/.ssh/keys.d/id_home-ops-ssh-key |
     ssh ubuntu@<public IP> 'sudo install -d -m 700 /root/.ssh && sudo tee /root/.ssh/authorized_keys'
   ```

   Without `ControlPath=none`, a shared connection (`ControlMaster`) keeps asking for a new password after the change: sshd checks its expiry only when a connection opens. The `tee` replaces the image's own line for root, which only prints a message and disconnects. Semaphore's key comes from the hosts playbook.
3. Turn password logins off, as root. sshd keeps the first value it reads, so the file has to sort before the image's own:

   ```sh
   printf 'PasswordAuthentication no\nKbdInteractiveAuthentication no\nPermitRootLogin prohibit-password\n' > /etc/ssh/sshd_config.d/00-keys-only.conf
   sshd -t && systemctl reload ssh
   sshd -T | grep -E '^(passwordauthentication|permitrootlogin)'
   ```

4. Install the updates and reboot. unifi-db won't start on a kernel before 7.0.14 ([why](https://jira.mongodb.org/browse/SERVER-121912)), and the image can come with one; `cat /proc/version_signature` ends with the version that counts.

   ```sh
   apt-get update && apt-get dist-upgrade -y && systemctl reboot
   ```

5. Add a 2 GB swapfile. Without it Hermes's code keeps getting evicted from the page cache and its gateway stalls ([safety.md](../services/hermes/safety.md#gateway-stalls)):

   ```sh
   fallocate -l 2G /swapfile && chmod 600 /swapfile && mkswap /swapfile && swapon /swapfile
   echo '/swapfile none swap sw 0 0' >> /etc/fstab
   printf 'vm.swappiness = 100\n' > /etc/sysctl.d/91-swap.conf
   printf 'fs.inotify.max_user_watches = 204800\n' > /etc/sysctl.d/90-custom.conf
   sysctl --system
   ```

6. Create the `docker` group before Docker does: `docker-socket-proxy.yaml` names its gid. 2375 is above the system range, where a package can take any number first (Ubuntu 26.04's chrony has 988).

   ```sh
   groupadd --gid 2375 docker
   ```

7. Install Docker from its own apt repository. `python3-requests` is all the role's Docker modules need; the Docker Python SDK isn't. The role only checks for both, in its preflight.

   ```sh
   apt-get update && apt-get install -y ca-certificates curl python3-requests
   install -m 0755 -d /etc/apt/keyrings
   curl -fsSL https://download.docker.com/linux/ubuntu/gpg -o /etc/apt/keyrings/docker.asc
   chmod a+r /etc/apt/keyrings/docker.asc
   printf '%s\n' 'Types: deb' 'URIs: https://download.docker.com/linux/ubuntu' 'Suites: resolute' \
     'Components: stable' 'Signed-By: /etc/apt/keyrings/docker.asc' > /etc/apt/sources.list.d/docker.sources
   apt-get update
   apt-get install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
   ```

Unattended upgrades install security updates, as Ubuntu sets them up; everything else comes from the hosts-update playbook ([deploy.md](deploy.md#host-updates)).

## 2. Tailnet

- Install Tailscale and log in as yourself, through the link it prints. Don't tag the node: the policy grants access to `autogroup:member`, which leaves tagged nodes out. Without `--accept-routes`, Linux ignores the subnet routes (`tailnet_routes`) over which Gatus pings the home Networks.

  ```sh
  curl -fsSL https://tailscale.com/install.sh | sh
  tailscale up --hostname vps --accept-routes
  ```

  While an old vps is still on the tailnet, use `--hostname vps-new`.
- Admin console → Machines → the node → ⋯ → Disable key expiry.
- Close the public IP: SSH and everything else come in over the tailnet only. First check that `ssh root@<tailnet IP>` works. If the tailnet is ever down, the way in is the KVM console in OVH's control panel, as `ubuntu` with its password.

  ```sh
  ufw default deny incoming
  ufw deny in on "$(ip route show default | awk '{print $5; exit}')"
  ufw allow in on tailscale0
  ufw allow from 172.16.0.0/12
  ufw --force enable
  ```

  Docker's networks (172.16.0.0/12) need to get in: traefik reaches syncthing, and Semaphore reaches SSH, on the Host itself. The rule for the public interface comes first, so nobody gets in there by faking such an address. Published container ports bypass ufw, so Services bind the tailnet IP. Check from outside the tailnet that no port answers: `nmap -Pn -p- <public IP>`.
- The tailnet IP is written once, in `ansible/group_vars/all/network.yaml` (`networks.tailnet.addresses.vps`); the `cloudflare` and `tailscale` stacks read it from there. Either restore the old IP on the new node in the Tailscale admin console, or set the new one in `network.yaml`.
- Check access from the laptop: `just ansible::playbook test-connection --limit vps`.
- Run the hosts playbook ([deploy.md](deploy.md#host-packages)): packages, the journal cap, iperf3, Glances and Semaphore's key. Before the node holds the vps's tailnet IP, add `-e ansible_host=<its current tailnet IP>`; iperf3 and Glances then retry until it does.

## 3. Data

While the old server still runs, copy from it. Otherwise restore the last backup.

### Copy from the old server

rsync keeps the owners, restic's SSH key and the caches, which a restore doesn't. Run it ahead of the move with the old server running, then again once its containers and cron are stopped: only that last pass gives consistent databases, and it has little left to send.

1. On the old server, make a temporary key (`ssh-keygen -t ed25519 -N '' -f /root/copy_key`). Add its public half to the new root's `authorized_keys`, behind `restrict,from="<old server's tailnet IP>"`.
2. On the old server, push both directories. The SQLite copies are left out because the restic Service's cron makes new ones every hour:

   ```sh
   rsync -aHAX --numeric-ids --delete --exclude=/data/restic/sqlite \
     -e 'ssh -i /root/copy_key -o IdentitiesOnly=yes' \
     /opt/data /opt/workspace root@<new server's tailnet IP>:/opt/
   ```

3. After the last pass, remove the key from both servers.

### Restore from the backup

1. Write restic's SSH setup only (its key is excluded from backups):

   ```sh
   just ansible::playbook services --tags restic,files --limit vps
   ```

2. Restore `/opt/data` as in [restore-backup.md](restore-backup.md), restoring everything (`--include /data --include /workspace`), before any Service starts.

## 4. Services

```sh
just ansible::playbook services --tags all --limit vps --check --diff
just ansible::playbook services --tags all --limit vps
```

## 5. One-time setup

- **Semaphore**: see [manual-setup.md](manual-setup.md). If `/opt/data/semaphore` was restored, its Key Store decrypts with the same `SEMAPHORE_ACCESS_KEY_ENCRYPTION` and nothing needs doing. Otherwise follow the setup at the top of `ansible/services/semaphore.yaml`. Either way, the SSH key in its Key Store must be in the new `root`'s `authorized_keys`.
- **aven**: only on a fresh database. Run the setup at the top of `ansible/services/aven.yaml`.
- Watch Gatus for the next hourly `restic-backup-vps` heartbeat.
