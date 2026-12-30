#!/usr/bin/env python3
# Self-test for the hermes quota-alerts cron script's notice rules. Run with `just docs-test`.
import importlib
import pathlib
import sqlite3
import sys
import unittest
from unittest import mock

# The script's dir is copied to the vps as-is, so keep __pycache__ out of it.
sys.dont_write_bytecode = True
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "ansible/services/data/hermes"))
qa = importlib.import_module("quota-alerts")

CHAT = "local-111"


def board():
    db = sqlite3.connect(":memory:")
    db.executescript(
        """CREATE TABLE tasks (id TEXT, title TEXT, assignee TEXT, status TEXT, model_override TEXT);
           CREATE TABLE task_runs (id INTEGER PRIMARY KEY, task_id TEXT, status TEXT, started_at INT, ended_at INT);
           CREATE TABLE kanban_notify_subs (task_id TEXT, platform TEXT, chat_id TEXT, thread_id TEXT);"""
    )
    return db


def card(db, id, status="ready", assignee="reviewer", chat=CHAT, runs=()):
    db.execute("INSERT INTO tasks VALUES (?, ?, ?, ?, 'some-model')", (id, f"Title {id}", assignee, status))
    if chat:
        db.execute("INSERT INTO kanban_notify_subs VALUES (?, 'local', ?, '')", (id, chat))
    for r in runs:
        add_run(db, id, r)


def add_run(db, id, status):
    ended = None if status == "running" else 2000
    db.execute("INSERT INTO task_runs (task_id, status, started_at, ended_at) VALUES (?, ?, 1000, ?)", (id, status, ended))


class Base(unittest.TestCase):
    def setUp(self):
        self.posts = []
        self.seen = {"cards": [], "rounds": {}, "spend": False}
        orig_push = qa.profile_io.push
        qa.profile_io.push = self.posts.append
        self.addCleanup(setattr, qa.profile_io, "push", orig_push)


RL = "rate_limited"


class Stuck(Base):
    def test_three_limited_runs_alert_once(self):
        db = board()
        card(db, "a", runs=[RL, RL, RL])
        qa.check_stuck(db, self.seen)
        qa.check_stuck(db, self.seen)
        self.assertEqual(len(self.posts), 1)
        self.assertIn("some-model", self.posts[0])

    def test_two_limited_runs_stay_quiet(self):
        db = board()
        card(db, "a", runs=["done", RL, RL])
        qa.check_stuck(db, self.seen)
        self.assertEqual(self.posts, [])

    def test_run_in_progress_does_not_end_the_spell(self):
        db = board()
        card(db, "a", runs=[RL, RL, RL])
        qa.check_stuck(db, self.seen)
        add_run(db, "a", "running")
        qa.check_stuck(db, self.seen)
        self.assertEqual(len(self.posts), 1)

    def test_normal_run_starts_a_new_spell(self):
        db = board()
        card(db, "a", runs=[RL, RL, RL])
        qa.check_stuck(db, self.seen)
        add_run(db, "a", "done")
        qa.check_stuck(db, self.seen)
        for _ in range(3):
            add_run(db, "a", RL)
        qa.check_stuck(db, self.seen)
        self.assertEqual(len(self.posts), 2)

    def test_finished_card_is_ignored(self):
        db = board()
        card(db, "a", status="done", runs=[RL, RL, RL])
        qa.check_stuck(db, self.seen)
        self.assertEqual(self.posts, [])

    def test_failed_post_is_retried_but_sent_ones_are_not(self):
        db = board()
        card(db, "a", runs=[RL, RL, RL])
        card(db, "b", runs=[RL, RL, RL])
        def fail_on_b(text):
            if "Card b" in text:
                raise SystemExit("send failed")
            self.posts.append(text)
        qa.profile_io.push = fail_on_b
        with self.assertRaises(SystemExit):
            qa.check_stuck(db, self.seen)
        self.assertEqual(self.seen["cards"], ["a"])


class Rounds(Base):
    def test_notices_every_round_from_the_third(self):
        db = board()
        card(db, "r1", status="done")
        card(db, "r2", status="done")
        qa.check_rounds(db, self.seen)
        self.assertEqual(self.posts, [])
        card(db, "r3")
        qa.check_rounds(db, self.seen)
        qa.check_rounds(db, self.seen)
        self.assertEqual(len(self.posts), 1)
        self.assertIn("round 3", self.posts[0])
        self.assertIn("Title r1", self.posts[0])
        card(db, "r4")
        qa.check_rounds(db, self.seen)
        self.assertIn("round 4", self.posts[1])

    def test_closed_goal_stays_quiet(self):
        db = board()
        for id in ("r1", "r2", "r3"):
            card(db, id, status="done")
        qa.check_rounds(db, self.seen)
        self.assertEqual(self.posts, [])

    def test_other_profiles_do_not_count(self):
        db = board()
        for id in ("w1", "w2", "w3"):
            card(db, id, assignee="writer")
        qa.check_rounds(db, self.seen)
        self.assertEqual(self.posts, [])


class Spend(Base):
    def tick(self, used):
        """One run with the 5-hour meter at `used` dollars of 12, or OpenCode down when None."""
        meter = {"usedMicroCents": str(int((used or 0) * 1e8)), "limitMicroCents": "1200000000", "resetsAt": "2026-12-31T05:00:00.000Z"}
        answer = {"return_value": {"access": {"meters": {"fiveHour": meter}}}} if used is not None else {"side_effect": qa.profile_io.Unavailable}
        with mock.patch.object(qa.usage, "console", **answer):
            qa.check_spend(self.seen)

    def test_one_notice_over_75_percent_then_rearms(self):
        self.tick(9)  # exactly 75%
        self.assertEqual(self.posts, [])
        self.tick(9.6)
        self.tick(11)
        self.assertEqual(len(self.posts), 1)
        self.assertIn("5 hours: $9.60 of $12 (80%)", self.posts[0])
        self.tick(1)
        self.tick(10)
        self.assertEqual(len(self.posts), 2)

    def test_opencode_down_keeps_the_state(self):
        self.tick(10)
        self.tick(None)
        self.tick(10)
        self.assertEqual(len(self.posts), 1)


if __name__ == "__main__":
    unittest.main()
