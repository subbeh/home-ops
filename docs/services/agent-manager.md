---
covers:
  - ansible/services/agent-manager.yaml
  - images/agent-manager/**
  - .github/workflows/image-agent-manager.yaml
---
# agent-manager

An always-on [agent-manager](https://github.com/wainmann/agent-manager) in a container on the vps, so the laptops and the phone share the same agent sessions. It works on the workspace Syncthing keeps on the vps, at the laptop's path (`/data/workspace`).

- **Image**: ours, built from `images/agent-manager` ([automation.md](../automation.md#image-build-githubworkflowsimage-agent-manageryaml)). It holds only system packages and sshd. The agent CLIs, agent-manager, aven and mate live in the home, `/opt/data/agent-manager/home`, where they update themselves and survive a Deploy.
- **Processes**: sshd, `agent-manager serve` (status, queued messages and alerts with no device connected) and `aven daemon`. The last two are retried every 30 seconds until they're installed.
- **Alerts**: a hook posts to a Discord webhook when a session waits or fails. `hooks.toml` is written by the Deploy, so change it in the Service file.

## What it can reach

- **Files**: the whole synced workspace. Treat the container as being as trusted as the laptop.
- **Network**: the internet, the tailnet and the home Networks, like the laptop. It sits on Docker's default network, so it reaches other Services only by the ports and names they publish.
- **Memory and CPU**: capped at 3 GB without swap and three of the four cores, to leave Hermes enough. Past the memory cap the kernel kills a process in the container.

## Setup

Once, from the laptop:

1. Create a webhook in Discord (channel settings → Integrations → Webhooks) and add it to `.bws.yaml` as `AGENT_MANAGER_DISCORD_WEBHOOK`.
2. After the first image build, make the package public on GitHub (Packages → agent-manager → Package settings), then deploy the Service.
3. Copy the binaries, the SSH files and what the dotfiles can't decrypt or fetch there:

   ```sh
   cd ~ && tar ch .ssh/authorized_keys .ssh/keys.d/id_github-ssh-key .local/bin/{mate,agent-manager,aven} \
     .claude.personal/{CLAUDE.md,settings.json,langfuse.env,crawl4ai-headers.json} .codex/AGENTS.md .config/opencode/{AGENTS.md,go.key} |
     ssh vps 'cd /opt/data/agent-manager/home && tar xp && chown -R 2000:2000 .'
   ```

4. Log in with `ssh -p 2222 sysadm@<vps tailnet name>`. Point SSH at the GitHub key in `~/.ssh/config` (`Host github.com`, `IdentityFile ~/.ssh/keys.d/id_github-ssh-key`), then run `STATEMATE_DIR=/data/workspace/dotfiles mate apply`. It picks the `container` profile. Skip its `docker-install` script: there's no systemd.
5. In a new login, sign in: `claude` (`/login`, the personal account), `codex login`, `gh auth login`, `atuin login`, and `aven sync join` with the invitation from `aven sync invite` on the laptop.
6. Bring over agent-manager's settings, from the laptop, then make new sessions start in a worktree:

   ```sh
   agent-manager export --settings --presets --groups - | ssh -p 2222 sysadm@<vps tailnet name> 'zsh -lc "agent-manager import -"'
   ssh -p 2222 sysadm@<vps tailnet name> 'zsh -lc "agent-manager settings set worktree_default on"'
   ```

   An imported group can have its own worktree setting, which wins: check them with `r` on the group's row.

Then on each device:

- **Laptops**: add a `Host` entry with the port to `~/.ssh/config`, connect once by hand to accept the host key, then add it in agent-manager with `C`. Diff review, the editor, restart and fork don't work on remote rows; for those, run `agent-manager` in the container over SSH.
- **Phone**: an SSH app over the tailnet, running `am-remote`. Add its public key to `~/.ssh/authorized_keys` in the container.

## Working in the shared workspace

Syncthing also syncs each repo's `.git`, and two machines writing to one leaves conflict copies in it.

- Sessions in the container work in a worktree, never in a main checkout. Worktrees aren't synced, so each machine has its own.
- Use a branch on one machine at a time.
- Commit to move work: a branch committed in the container shows up on the laptop once Syncthing has caught up, to check out and build there.
- git's automatic gc is off in the container.
- Commits made there are unsigned, since the GPG key isn't there.

## Deploying

Every Deploy recreates the container, which ends all running agents, so it's never Auto-deployed and its Renovate PRs never automerge. Deploy it by hand when nothing is working:

```sh
just ansible::playbook services --tags agent-manager
```

Afterwards, and after a reboot of the vps, bring a session back with its conversation with `agent-manager revive <id>`, or revive all of them from the manager.

A new system package goes in `images/agent-manager/Dockerfile`: sudo doesn't work in the container, and anything installed outside the home is gone after a Deploy.
