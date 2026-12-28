#!/usr/bin/env bash
# Runs sshd, plus agent-manager's headless manager and aven's sync daemon as sysadm.
set -euo pipefail

key=/etc/ssh/keys/ssh_host_ed25519_key
[[ -f $key ]] || ssh-keygen -q -t ed25519 -N '' -f "$key"

# Restarts a command when it ends. Waits while it isn't installed: a new home starts out empty.
keep() {
  while :; do
    # A login shell, for the PATH the dotfiles set up.
    setpriv --reuid=sysadm --regid=sysadm --init-groups env -i \
      HOME=/home/sysadm USER=sysadm LOGNAME=sysadm SHELL=/usr/bin/zsh LANG=C.UTF-8 \
      PATH=/home/sysadm/.local/bin:/usr/local/bin:/usr/bin \
      zsh -lc 'cd; command -v "$1" >/dev/null || exit 0; exec "$@"' keep "$@" || true
    sleep 30
  done
}
keep agent-manager serve &
keep aven daemon &

exec /usr/bin/sshd -D -e
