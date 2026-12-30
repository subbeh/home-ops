"""The default Profile's quota-alerts cron job (docs/services/hermes/kanban.md#quota-alerts).

Pushes a notice to the Hermes Mobile app, one per event, when a Kanban card keeps hitting the usage limit, a goal
enters a third or later review round, or the OpenCode Go plan's 5-hour usage passes 75%. It runs with
--no-agent and posts through `hermes send`, so it makes no model call and still reports when the
limit has hit every model. Empty stdout keeps the job silent; a crash makes Hermes post the error.
"""

import importlib
import json
import re
import sqlite3
import time
from itertools import takewhile
from pathlib import Path

import profile_io

# Lives next to this script; its name isn't importable with an import statement.
usage = importlib.import_module("go-usage")

STUCK_RUNS = 3
REVIEW_ROUNDS = 3
# Notices sent so far, next to this script; survives a Deploy like the rest of the data dir.
SEEN = Path(__file__).with_suffix(".seen.json")


def reset_time(card):
    log = profile_io.HOME / "kanban" / "logs" / f"{card}.log"
    found = re.findall(r"Limit resets at [^\n]*", log.read_text(errors="replace")) if log.exists() else []
    return found[-1] if found else "Reset time unknown."


def stuck_cards(db):
    """Open cards whose last STUCK_RUNS finished runs were all rate-limited: Hermes requeues those
    without counting a failure, so they never block. A run in progress doesn't end the spell."""
    open_cards = db.execute(
        "SELECT id, title, assignee, model_override FROM tasks WHERE status IN ('ready', 'running')"
    ).fetchall()
    for card, title, profile, model in open_cards:
        runs = db.execute(
            "SELECT status, started_at FROM task_runs WHERE task_id = ? AND ended_at IS NOT NULL ORDER BY id DESC",
            (card,),
        ).fetchall()
        streak = list(takewhile(lambda r: r[0] == "rate_limited", runs))
        if len(streak) >= STUCK_RUNS:
            yield {"id": card, "title": title, "profile": profile, "model": model, "runs": len(streak), "since": streak[-1][1]}


def stuck_notice(c):
    secs = int(time.time()) - c["since"]
    model = c["model"] or profile_io.profile_model(c["profile"])
    return (
        f'⚠ Card {c["id"]} "{c["title"]}" has hit the usage limit on its last {c["runs"]} runs and is stuck, '
        f"holding a Kanban slot ({c['profile']}, {model}, {secs // 3600}h {secs % 3600 // 60}m so far). "
        f"{reset_time(c['id'])}\n"
        f"Wait for the reset, or switch model: `hermes kanban set-model {c['id']} <model> --provider opencode-go`."
    )


def check_stuck(db, seen):
    stuck = list(stuck_cards(db))
    ids = {c["id"] for c in stuck}
    seen["cards"] = [c for c in seen["cards"] if c in ids]  # one that ran normally starts a new spell
    for card in stuck:
        if card["id"] not in seen["cards"]:
            profile_io.push(stuck_notice(card))
            seen["cards"].append(card["id"])


def review_rounds(db):
    """Reviewer cards per goal, for goals still open. Every card of a goal shares the app chat
    that started it. The title, one of the goal's cards', tells the notice which goal it is."""
    # shortcut: two goals started in one app chat count as one; upgrade if that becomes common.
    return db.execute(
        """SELECT s.chat_id, COUNT(DISTINCT t.id), MIN(t.title) FROM tasks t
           JOIN kanban_notify_subs s ON s.task_id = t.id
           WHERE t.assignee = 'reviewer' AND t.status != 'archived' AND s.platform = 'local'
           GROUP BY s.chat_id HAVING COUNT(DISTINCT t.id) >= ? AND SUM(t.status != 'done') > 0""",
        (REVIEW_ROUNDS,),
    ).fetchall()


def check_rounds(db, seen):
    for chat, rounds, title in review_rounds(db):
        if rounds > seen["rounds"].get(chat, 0):
            profile_io.push(
                f"⚠ The goal of card '{title}' is on review round {rounds}. Each round reruns the costliest model over everything "
                "written so far. To stop it: `hermes kanban block <card> <why>`.",
            )
            seen["rounds"][chat] = rounds


def check_spend(seen):
    """The plan's 5-hour meter, shared by every model: once it's full, every Profile stops."""
    try:
        meter = usage.console("go/status")["access"]["meters"]["fiveHour"]
    except profile_io.Unavailable:
        return  # OpenCode is down: the next tick catches up
    over = int(meter["usedMicroCents"]) > usage.FLAG * int(meter["limitMicroCents"])
    if over and not seen["spend"]:
        profile_io.push(f"OpenCode Go usage, shared by all models:\n{usage.meter_line('5 hours', meter)}")
    seen["spend"] = over  # dropping back under re-arms it


def main():
    seen = json.loads(SEEN.read_text()) if SEEN.exists() else {"cards": [], "rounds": {}, "spend": False}
    db = sqlite3.connect(f"file:{profile_io.HOME}/kanban.db?mode=ro", uri=True)
    try:
        check_stuck(db, seen)
        check_rounds(db, seen)
        check_spend(seen)
    finally:
        # Also on a failed post, so what was already sent isn't sent again.
        SEEN.write_text(json.dumps(seen))


if __name__ == "__main__":
    main()
