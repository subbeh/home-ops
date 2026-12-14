"""The morning brief's Kanban lines (docs/services/hermes/profiles.md#cron-jobs).

Prints how many cards are running and blocked, then each blocked card and each other card that
hasn't moved for over a day, with how long. It reads kanban.db because `hermes kanban list` doesn't
say since when a card is blocked. It always exits 0, so the brief still posts.
"""

import sqlite3
import time
from pathlib import Path

STUCK = 24 * 3600
DATA = Path(__file__).resolve().parent.parent
# The events that start a new wait. Claims, crashes and rate limits aren't here: a card that loops
# through them hasn't moved. A card waiting on its parents (todo) is left out: a stuck parent is named.
MOVES = "'created', 'promoted', 'promoted_manual', 'unblocked', 'blocked', 'gave_up', 'block_loop_detected', 'review_requested'"


def age(secs):
    hours = int(secs) // 3600
    return f"{hours // 24}d {hours % 24}h" if hours >= 24 else f"{hours}h" if hours else "under 1h"


def report(db, now):
    cards = db.execute(
        f"""SELECT t.id, t.title, t.assignee, t.status, MAX(e.created_at) FROM tasks t
            JOIN task_events e ON e.task_id = t.id AND e.kind IN ({MOVES})
            WHERE t.status IN ('running', 'blocked', 'ready', 'review', 'triage')
            GROUP BY t.id ORDER BY MAX(e.created_at)"""
    ).fetchall()
    count = {s: sum(c[3] == s for c in cards) for s in ("running", "blocked")}
    named = [c for c in cards if c[3] == "blocked" or now - c[4] > STUCK]
    if not named and not count["running"]:
        return "Kanban: none."
    lines = [f"Kanban: {count['running']} running, {count['blocked']} blocked"]
    for id, title, profile, status, since in named:
        # Titles are model-written and can be a whole goal: one short line, no @everyone.
        title = " ".join(title.split()).replace("@", "@​")
        title = title if len(title) <= 80 else title[:79] + "…"
        state = "blocked" if status == "blocked" else f"stuck in {status}"
        lines.append(f'- {id} "{title}" ({profile or "unassigned"}): {state} for {age(now - since)}')
    return "\n".join(lines)


def main():
    try:
        print(report(sqlite3.connect(f"file:{DATA}/kanban.db?mode=ro", uri=True), time.time()))
    except sqlite3.Error as e:  # a schema change in a Version Bump included
        print(f"Kanban board unavailable: kanban.db couldn't be read ({e}).")


if __name__ == "__main__":
    main()
