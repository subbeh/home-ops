#!/usr/bin/env bash
# Self-test for ansible/playbooks/files/sudoers-ops: which commands sudo lets the ops login run. Needs Docker;
# runs in a throwaway Debian 13 container, whose sudo matches the home Hosts'.
set -euo pipefail
[[ ${1:-} == inside ]] || exec docker run --rm -v "$(cd "$(dirname "$0")/.." && pwd):/repo:ro" debian:13 /repo/scripts/sudoers-ops.test.sh inside

apt-get -qq update >/dev/null && apt-get -qq install -y sudo >/dev/null 2>&1
useradd -m ops
for b in /usr/bin/docker /usr/bin/ss /usr/sbin/pct; do printf '#!/bin/sh\n' >"$b" && chmod +x "$b"; done
install -m 440 /repo/ansible/playbooks/files/sudoers-ops /etc/sudoers.d/ops
visudo -cf /etc/sudoers.d/ops >/dev/null
fails=0
check() {
    local want=$1 got=deny
    shift
    sudo -l -U ops "$@" >/dev/null 2>&1 && got=allow
    [[ $got == "$want" ]] || { echo "FAIL: $want expected, got $got: $*"; fails=$((fails + 1)); }
}
check allow docker ps
check allow docker ps -a --filter name=whoami --format '{{.Names}} | {{.Status}} | {{.Image}}'
check allow docker logs --tail 40 whoami
check allow docker logs -n 100 --since 2026-12-14T05:55:00Z --until 10m -t whoami
check allow docker events --since 2026-12-14T05:55:00Z --until 2026-12-14T06:10:00Z --filter container=whoami --format '{{.Time}} {{.Action}} {{.Actor.Attributes.exitCode}}'
check allow docker inspect --format 'restart={{.HostConfig.RestartPolicy.Name}} count={{.RestartCount}}' whoami
check allow docker inspect --format '{{json .State}}' whoami traefik
check allow docker stats --no-stream
check allow docker images --filter reference=traefik/whoami
check allow ss -tlnp
check allow pct list
check allow pct status 101
# Global flags after a subcommand could load a config the ops user wrote, and run its plugins as root.
check deny docker ps --config cfg
check deny docker ps --format '{{.Names}}' --config cfg
check deny docker ps -H tcp://x
check deny docker --config cfg ps
check deny docker logs --since --config cfg whoami
check deny docker inspect --format '{{.State}}' --config cfg whoami
check deny docker events --format '{{.Time}}' --config cfg
# A container's env holds the secrets of no_log Services.
check deny docker inspect --format '{{.Config.Env}}' whoami
check deny docker inspect --format '{{json .}}' whoami
check deny docker inspect whoami
check deny docker logs -f whoami
check deny docker stop whoami
check deny docker exec whoami sh
check deny ss -K
check deny pct stop 101
echo "sudoers-ops: $fails failed"
((fails == 0))
