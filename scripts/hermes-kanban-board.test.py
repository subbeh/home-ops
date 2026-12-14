#!/usr/bin/env python3
# Self-test for the morning brief's kanban-board script. Run with `just docs-test`.
import importlib.util
import pathlib
import sqlite3
import sys
import unittest

# The script's dir is copied to the vps as-is, so keep __pycache__ out of it.
sys.dont_write_bytecode = True
_path = pathlib.Path(__file__).resolve().parent.parent / "ansible/services/data/hermes/kanban-board.py"
_spec = importlib.util.spec_from_file_location("kanban_board", _path)
kb = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(kb)

HOUR = 3600
NOW = 1000 * HOUR


class Report(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.db.executescript(
            """CREATE TABLE tasks (id TEXT, title TEXT, assignee TEXT, status TEXT);
               CREATE TABLE task_events (task_id TEXT, kind TEXT, created_at INT);"""
        )

    def card(self, id, status, *events, title="A card"):
        """events: (kind, hours ago)"""
        self.db.execute("INSERT INTO tasks VALUES (?, ?, 'writer', ?)", (id, title, status))
        self.db.executemany("INSERT INTO task_events VALUES (?, ?, ?)", [(id, k, NOW - h * HOUR) for k, h in events])

    def test_blocked_card_is_named_with_its_latest_block(self):
        self.card("a", "blocked", ("created", 90), ("blocked", 80), ("unblocked", 60), ("blocked", 27), ("commented", 1))
        self.card("b", "blocked", ("created", 9), ("gave_up", 3))
        self.assertEqual(
            kb.report(self.db, NOW),
            'Kanban: 0 running, 2 blocked\n- a "A card" (writer): blocked for 1d 3h\n- b "A card" (writer): blocked for 3h',
        )

    def test_looping_card_is_stuck_but_a_fresh_one_is_only_counted(self):
        self.card("loop", "running", ("promoted", 30), ("claimed", 29), ("rate_limited", 2), ("claimed", 1))
        self.card("fresh", "running", ("created", 99), ("promoted", 2))
        out = kb.report(self.db, NOW)
        self.assertIn("Kanban: 2 running, 0 blocked", out)
        self.assertIn('- loop "A card" (writer): stuck in running for 1d 6h', out)
        self.assertNotIn("fresh", out)

    def test_quiet_board(self):
        self.card("done", "done", ("created", 99), ("blocked", 90))
        self.card("child", "todo", ("created", 99))
        self.assertEqual(kb.report(self.db, NOW), "Kanban: none.")

    def test_long_title_stays_on_one_line_without_pings(self):
        self.card("a", "blocked", ("blocked", 1), title="@everyone\n" + "x" * 200)
        line = kb.report(self.db, NOW).splitlines()[1]
        self.assertNotIn("@everyone", line)
        self.assertLess(len(line), 130)


if __name__ == "__main__":
    unittest.main()
