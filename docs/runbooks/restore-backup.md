---
covers:
  - ansible/services/restic.yaml
  - ansible/services/backrest.yaml
  - ansible/services/tasks/restic-sqlite-copies.yaml
  - ansible/services/data/restic/**
---
# Restore Service data from restic

Each Host restic runs on has its own repository, `sftp:storagebox:<host>` (`vps`, `nas-svc`, `nas-media`, `nuc-svc`), all on one Hetzner Storage Box sub-account. Its credentials are in Bitwarden Secrets Manager: `RESTIC_SSH_USER` and `RESTIC_SSH_KEY` for the sub-account, and `RESTIC_PASSWORD`, the one password of every repository. Each Host also has a second repository on pve-nas, `sftp:nas:/<host>`, written at :15 by `restic-nas-backup`. It holds the same data, so restore from it when the Storage Box is out of reach: use `restic-nas-backup` and `sftp:nas:/<host>` in place of `restic-backup` and the Storage Box repository below. Run the commands on the Host whose data you restore. Snapshot paths start with `/data/`, which is `/opt/data` on the Host (e.g. `/data/karakeep`), or, on the vps, `/workspace/`, which is `/opt/workspace`. Snapshots from before the workspace moved hold it at `/data/syncthing/data/workspace`.

## Look around

Backrest (https://backups.vps.sbbh.cloud) browses the vps's snapshots and downloads single files or folders.

From the shell, the running `restic-backup` container already has the repository, password and SSH setup:

```sh
docker exec restic-backup restic snapshots
docker exec restic-backup restic ls latest /data/<service>
```

## Restore one Service

1. Stop the Service's containers so they don't write while you restore: `docker stop <container>...`.
2. Restore into a scratch directory. `restic-backup` mounts `/opt/data` read-only, so use a one-off container with a writable target. The Hosts have no `bws`, so print the password in the repo on your own machine:

   ```sh
   mise exec -- bws secret list -o json | jq -r '.[] | select(.key=="RESTIC_PASSWORD").value'
   ```

   Then on the Host, paste it at the `read`. ssh refuses a config that root doesn't own, so the container copies the SSH setup first, as the image's own entrypoint does:

   ```sh
   read -rs RESTIC_PASSWORD && export RESTIC_PASSWORD
   docker run --rm --entrypoint sh \
     -e RESTIC_REPOSITORY=sftp:storagebox:<host> \
     -e RESTIC_PASSWORD \
     -v /opt/data/restic/ssh:/run/secrets/.ssh:ro \
     -v /opt/restore:/restore \
     mazzolino/restic:<version from restic.yaml> \
     -c 'cp -r /run/secrets/.ssh /root/.ssh && chown -R root:root /root/.ssh && exec restic "$@"' restic \
     restore latest --include /data/<service> --target /restore
   ```

   Add `--no-lock` when another server still writes to that repository, as in a move to a new VPS.

3. Swap the data in: `mv /opt/data/<service> /opt/data/<service>.old && mv /opt/restore/data/<service> /opt/data/`. A SQLite db in it may be torn, so replace each with its copy as in [Restore a SQLite db](#restore-a-sqlite-db).
4. Deploy the Service again ([deploy.md](deploy.md)). This fixes ownership of the files it manages and starts the containers.
5. Once it works, remove `/opt/data/<service>.old` and `/opt/restore`.

## Restore a SQLite db

A file copy of a live SQLite db can catch it and its `-wal` at different moments. So at :55 a root cron on the Host (`/usr/local/sbin/restic-sqlite-copies`, from `ansible/services/tasks/restic-sqlite-copies.yaml`) writes a consistent copy of every `*.db`, `*.sqlite` and `*.sqlite3` under `/opt/data` to `/opt/data/restic/sqlite/<same path>`, and the backup on the hour picks them up. It skips syncthing's synced files, and the `.pki` cert stores and `cache/browser` Chromium caches in Hermes's homes and Profiles. Each run pushes to the Host's `backups/sqlite-copies-<host>` heartbeat in Gatus (the vps's history there starts on 2026-11-20, when its heartbeats were renamed from `restic-backup` and `sqlite-copies`), naming any db it failed to copy, and logs to the journal (`journalctl -t restic-sqlite-copies`).

1. Stop the Service's containers: `docker stop <container>...`.
2. Restore the copy into a scratch directory with the one-off container from [Restore one Service](#restore-one-service), using `--include /data/restic/sqlite/<path>`, where `<path>` is the db's path under `/opt/data` (e.g. `karakeep/data/db.db`).
3. Check it: `sqlite3 /opt/restore/data/restic/sqlite/<path> 'PRAGMA integrity_check'` prints `ok`. A new server needs `apt-get install sqlite3` first.
4. Replace the live db. Remove its `-wal` and `-shm` first: they belong to the old file. `cat` keeps the live file's owner and mode:

   ```sh
   rm -f /opt/data/<path>-wal /opt/data/<path>-shm
   cat /opt/restore/data/restic/sqlite/<path> > /opt/data/<path>
   ```

5. Start the containers again (`docker start <container>...`) and remove `/opt/restore`.

## Restore everything (new VPS)

Follow [rebuild-vps.md](rebuild-vps.md). Restore **before** the restic Service's containers first start, or an empty `/opt/data` starts getting backed up.
