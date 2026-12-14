"""The default Profile's weekly-releases cron job (docs/services/hermes/profiles.md#cron-jobs).

Prints the past week's stable GitHub releases, with their notes, of the assigned Services and of
EXTRA, for the model to summarise. With none it posts one line itself and makes no model call. A
failure makes Hermes post the error.
"""

import importlib
import json
from datetime import datetime, timedelta, timezone

# Both live next to this script; their names aren't importable with an import statement.
alerts = importlib.import_module("quota-alerts")
releases = importlib.import_module("service-releases")

# Watched besides the Services: name: (GitHub repo, ""). One line each.
EXTRA = {
    "Claude Code": ("anthropics/claude-code", ""),
    "agent-manager": ("wainmann/agent-manager", ""),
}
# The job has no tools to open a link with, so it gets more of the notes than the daily brief.
NOTES_MAX = 12000


def week_start(now):
    """Monday 07:00 local time a week before the latest run's, so a rerun later that week covers the same releases."""
    # shortcut: assumes the job's Monday 07:00 schedule, and a week with no run is never made up; keep the last good run's time when either bites.
    return (now - timedelta(days=now.weekday() + 7)).replace(hour=7, minute=0, second=0, microsecond=0)


def main():
    token = releases.read_token()
    services = releases.upstreams(releases.fetch(token, releases.FILES)["repository"]) | EXTRA
    data = releases.fetch(token, releases.releases_query([r for r, _ in services.values() if r]))
    since = week_start(datetime.now()).astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    out = releases.report(services, data, since, "in the past week", NOTES_MAX)
    if out[0].endswith("none."):
        alerts.post(alerts.HOME_CHANNEL, out[0])
        print(json.dumps({"wakeAgent": False}))
        return
    print("\n".join(out))


if __name__ == "__main__":
    main()
