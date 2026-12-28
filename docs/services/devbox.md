---
covers:
  - ansible/services/devbox.yaml
  - images/devbox/**
  - .github/workflows/image-devbox.yaml
---
# devbox

An always-on [agent-manager](https://github.com/wainmann/agent-manager) in a container on the vps, so the laptops and the phone share the same agent sessions. It works on the workspace Syncthing keeps on the vps, at the laptop's path (`/data/workspace`).

- **Image**: ours, built from `images/devbox` ([automation.md](../automation.md#image-build-githubworkflowsimage-devboxyaml)). It holds only system packages and sshd. The agent CLIs, agent-manager, aven and mate live in the home, `/opt/data/devbox/home`, so they survive a Deploy.
- **Processes**: sshd, `agent-manager serve` (status and queued messages with no device connected) and `aven daemon`. The last two are retried every 30 seconds until they're installed.

## What it can reach

- **Files**: the whole synced workspace. Treat the container as being as trusted as the laptop.
- **Network**: the internet, the tailnet and the home Networks, like the laptop. It sits on Docker's default network, so it reaches other Services only by the ports and names they publish.
- **Memory and CPU**: capped at 3 GB without swap and three of the four cores, to leave Hermes enough. Past the memory cap the kernel kills a process in the container.

## Setup

Once, from the laptop:

1. After the first image build, make the package public on GitHub (Packages → devbox → Package settings), then deploy the Service. The Deploy writes the dotfiles' age key from `DEVBOX_AGE_KEY`.
2. Copy the SSH files and mate's encrypted secrets cache, which is too big for Secrets Manager. There's no Bitwarden in the container, so copy the cache again after a secret in the dotfiles changes:

   ```sh
   cd ~ && tar ch .ssh/authorized_keys .ssh/keys.d/id_github-ssh-key .local/state/statemate/secrets.age |
     ssh vps 'cd /opt/data/devbox/home && tar xp && chown -R 2000:2000 .'
   ```

3. Log in with `ssh -p 2222 sysadm@<vps tailnet name>`, then build mate and agent-manager from the workspace into the home. Run the same commands again to update them:

   ```sh
   make -C /data/workspace/projects/statemate install
   GOBIN=~/.local/bin make -C /data/workspace/projects/agent-manager install
   ```

4. Run `gh auth login`, which some of the dotfiles' scripts need, then `STATEMATE_DIR=/data/workspace/dotfiles ~/.local/bin/mate apply`. It installs the agent CLIs and aven, and picks the `devbox` profile. Answer no when it offers to install packages: sudo doesn't work in the container.
5. In a new login, sign in: `claude` (`/login`, the personal account), `codex login`, and `aven sync join` with the invitation from `aven sync invite` on the laptop.
6. Bring over agent-manager's settings, from the laptop, then make new sessions start in a worktree:

   ```sh
   agent-manager export --settings --presets --groups - | ssh -p 2222 sysadm@<vps tailnet name> 'zsh -lc "agent-manager import -"'
   ssh -p 2222 sysadm@<vps tailnet name> 'zsh -lc "agent-manager settings set worktree_default on"'
   ```

   An imported group can have its own worktree setting, which wins: check them with `r` on the group's row.

Then on each device:

- **Laptops**: add a `Host` entry with the port to `~/.ssh/config`, connect once by hand to accept the host key, then add it in agent-manager with `C`. Diff review, the editor, restart and fork don't work on remote rows; for those, run `agent-manager` in the container over SSH.
- **Phone**: an SSH app over the tailnet, running `am-remote`. Add its public key in the dotfiles, since they write the container's `~/.ssh/authorized_keys`.

## Working in the shared workspace

Syncthing also syncs each repo's `.git`, and two machines writing to one leaves conflict copies in it.

- Sessions in the container work in a worktree, never in a main checkout. Worktrees aren't synced, so each machine has its own.
- Use a branch on one machine at a time.
- Commit to move work: a branch committed in the container shows up on the laptop once Syncthing has caught up, to check out and build there.
- git's automatic gc is off in the container.
- Commits made there are signed with the GitHub SSH key, since the GPG key isn't there. Add the SSH key to GitHub once as a signing key, or they show as unverified.

## Deploying

Every Deploy recreates the container, which ends all running agents, so it's never Auto-deployed and its Renovate PRs never automerge. Deploy it by hand when nothing is working:

```sh
just ansible::playbook services --tags devbox
```

Afterwards, and after a reboot of the vps, bring a session back with its conversation with `agent-manager revive <id>`, or revive all of them from the manager.

A new system package goes in `images/devbox/Dockerfile`: sudo doesn't work in the container, and anything installed outside the home is gone after a Deploy.
