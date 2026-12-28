"""The ops Profile's hosts-update-results cron job (docs/services/hermes/profiles.md#monthly-host-updates).

Prints how each Host update went, once every started one has ended, and Hermes pushes that to the app. It
runs with --no-agent, so it makes no model call; empty stdout keeps the job silent.
"""

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import profile_io

# On the services network, which hermes joins; project 1, as in the homelab plugin.
TASKS_URL = "http://semaphore:3000/api/project/1/tasks/last"
RUN_URL = "https://semaphore.vps.sbbh.cloud/project/1/history?t="
TEMPLATE = "hosts-update"
# A vps update can restart Semaphore, which then never ends that run. Well over the playbook's 1-hour cap.
CUT_OFF = timedelta(hours=3)
# The newest task already reported, next to this script; survives a Deploy like the rest of the data dir.
SEEN = Path(__file__).with_suffix(".seen.json")


def line(task):
    hosts = ", ".join((task.get("params") or {}).get("limit") or ["every Host"])
    if task["status"] == "success":
        return f"✅ {hosts}"
    result = {"error": "failed", "stopped": "stopped"}.get(task["status"], "no result")
    # Upgrading Docker there restarts Semaphore in the middle of its own run.
    note = " (may have gone through: this update can restart Semaphore)" if hosts == "vps" else ""
    return f"❌ {hosts}: {result}{note} {RUN_URL}{task['id']}"


def report(tasks, seen, now):
    """The notice, or None while there is nothing new or a run is still going, and the newest id reported."""
    new = sorted((t for t in tasks if t["tpl_alias"] == TEMPLATE and t["id"] > seen), key=lambda t: t["id"])
    for t in new:
        age = now - datetime.fromisoformat(t.get("start") or t["created"])
        if t["status"] not in ("success", "error", "stopped") and age < CUT_OFF:
            return None, seen
    if not new:
        return None, seen
    return "Host updates finished:\n" + "\n".join(map(line, new)), new[-1]["id"]


def main():
    try:
        tasks = json.loads(profile_io.read(TASKS_URL, f"Bearer {profile_io.key('HERMES_OPS_SEMAPHORE_TOKEN')}"))
    except profile_io.Unavailable:
        return  # Semaphore is down, which Gatus reports: the next tick catches up
    if not SEEN.exists():  # the first run reports no old ones
        SEEN.write_text(json.dumps(max((t["id"] for t in tasks), default=0)))
        return
    notice, seen = report(tasks, json.loads(SEEN.read_text()), datetime.now(timezone.utc))
    if notice:
        print(notice)
        SEEN.write_text(json.dumps(seen))


if __name__ == "__main__":
    main()
