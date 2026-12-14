#!/usr/bin/env python3
# Self-test for the hermes github-updates script's report. Run with `just docs-test`.
import importlib.util
import pathlib
import sys
import unittest

# The script's dir is copied to the vps as-is, so keep __pycache__ out of it.
sys.dont_write_bytecode = True
_path = pathlib.Path(__file__).resolve().parent.parent / "ansible/services/data/hermes/github-updates.py"
_spec = importlib.util.spec_from_file_location("github_updates", _path)
gu = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(gu)

SINCE = "2026-11-15T06:00:00Z"
NEW, OLD = "2026-11-15T20:00:00Z", "2026-11-14T20:00:00Z"


def pr(n, draft=False, review=None, checks="SUCCESS", mergeable="MERGEABLE", timeline=()):
    commits = [{"commit": {"statusCheckRollup": checks and {"state": checks}}}]
    return {"url": f"https://github.com/o/r/pull/{n}", "number": n, "title": f"PR {n}", "isDraft": draft, "reviewDecision": review,
            "mergeable": mergeable, "repository": {"nameWithOwner": "o/r"}, "commits": {"nodes": commits}, "timelineItems": {"nodes": list(timeline)}}


def comment(who, at):
    return {"__typename": "IssueComment", "author": {"login": who}, "createdAt": at}


def review(who, at, state, inline=0):
    return {"__typename": "PullRequestReview", "author": {"login": who}, "state": state, "submittedAt": at, "comments": {"totalCount": inline}}


def commit(who, at, name="Git Name"):
    return {"__typename": "PullRequestCommit", "commit": {"committedDate": at, "author": {"name": name, "user": who and {"login": who}}}}


def issue(n, comments=(), events=()):
    return {"url": f"https://github.com/o/r/issues/{n}", "number": n, "title": f"Issue {n}", "repository": {"nameWithOwner": "o/r"},
            "comments": {"nodes": [{"author": who and {"login": who}, "createdAt": at} for who, at in comments]},
            "timelineItems": {"nodes": [{"__typename": t, "actor": {"login": who}, "createdAt": at} for t, who, at in events]}}


def data(author=(), assignee=(), issues_author=(), issues_assignee=()):
    out = {f"p{i}": {"nodes": list(n)} for i, n in enumerate([author, assignee])}
    out.update({f"i{i}": {"nodes": list(n)} for i, n in enumerate([issues_author, issues_assignee])})
    out["viewer"] = {"login": "me"}
    return out


class PRs(unittest.TestCase):
    def test_none(self):
        self.assertEqual(gu.pr_lines(data(), SINCE), ["Open GitHub PRs: none."])

    def test_states(self):
        out = "\n".join(gu.pr_lines(data(author=[pr(1, draft=True, review="CHANGES_REQUESTED", checks="FAILURE", mergeable="CONFLICTING"), pr(2, review="APPROVED", checks=None)]), SINCE))
        self.assertIn("Open GitHub PRs (2):", out)
        self.assertIn("- o/r#1 PR 1 (yours) https://github.com/o/r/pull/1: draft; review: changes requested; checks: failing; merge conflicts", out)
        self.assertIn("- o/r#2 PR 2 (yours) https://github.com/o/r/pull/2: review: approved; checks: none", out)

    def test_waiting_and_pending(self):
        out = "\n".join(gu.pr_lines(data(assignee=[pr(3, review="REVIEW_REQUIRED", checks="PENDING", mergeable="UNKNOWN")]), SINCE))
        self.assertIn("(assigned) https://github.com/o/r/pull/3: review: waiting; checks: pending", out)

    def test_merges_roles(self):
        out = "\n".join(gu.pr_lines(data(author=[pr(4)], assignee=[pr(4)]), SINCE))
        self.assertIn("Open GitHub PRs (1):", out)
        self.assertIn("(yours, assigned)", out)

    def test_others_changes(self):
        timeline = [review("al", NEW, "CHANGES_REQUESTED", inline=2), review("bo", NEW, "APPROVED"), review("cy", NEW, "COMMENTED"),
                    comment("bo", NEW), commit("dee", NEW), commit(None, NEW)]
        out = gu.pr_lines(data(author=[pr(5, timeline=timeline)]), SINCE)
        self.assertTrue(out[1].endswith("checks: passing; since yesterday: changes requested by al; approved by bo; 4 new comments from al, cy, bo; 2 new commits from dee, Git Name"), out[1])

    def test_quiet_pr_has_no_change_part(self):
        # The last one is the user's own unsubmitted review.
        timeline = [comment("al", OLD), review("al", OLD, "APPROVED"), commit("al", OLD), comment("me", NEW), review("me", NEW, "COMMENTED", inline=1),
                    commit("me", NEW), review("me", None, "PENDING", inline=1)]
        out = gu.pr_lines(data(author=[pr(6, timeline=timeline)]), SINCE)
        self.assertTrue(out[1].endswith("/pull/6: review: waiting; checks: passing"), out[1])


class Issues(unittest.TestCase):
    def test_none(self):
        self.assertEqual(gu.issue_lines(data(), SINCE), ["GitHub issues with updates since yesterday: none."])

    def test_others_activity(self):
        i = issue(5, comments=[("al", NEW), ("bo", NEW), ("al", NEW), ("me", NEW), ("cy", OLD)], events=[("ClosedEvent", "dee", NEW)])
        out = gu.issue_lines(data(issues_author=[i], issues_assignee=[i]), SINCE)
        self.assertEqual(out[0], "GitHub issues with updates since yesterday (1):")
        self.assertEqual(out[1], "- o/r#5 Issue 5 (yours, assigned) https://github.com/o/r/issues/5: 3 new comments from al, bo; closed by dee")

    def test_skips_own_and_old_activity(self):
        i = issue(6, comments=[("me", NEW), ("cy", OLD)], events=[("ReopenedEvent", "me", NEW)])
        self.assertEqual(gu.issue_lines(data(issues_assignee=[i]), SINCE), ["GitHub issues with updates since yesterday: none."])

    def test_deleted_author(self):
        out = gu.issue_lines(data(issues_author=[issue(7, comments=[(None, NEW)])]), SINCE)
        self.assertIn("1 new comment from ghost", out[1])


class Errors(unittest.TestCase):
    def test_skips_unreadable_and_says_why(self):
        d = data(author=[None, pr(8)], issues_author=[None])
        self.assertIn("Open GitHub PRs (1):", gu.pr_lines(d, SINCE))
        self.assertEqual(gu.issue_lines(d, SINCE), ["GitHub issues with updates since yesterday: none."])
        msg = "The 'x' organization forbids access via a fine-grained personal access tokens if the token's lifetime is greater than 366 days. Please adjust"
        self.assertEqual(gu.error_lines([msg, msg]), ["GitHub: 2 PRs or issues couldn't be read: The 'x' organization forbids access via a fine-grained personal access tokens if the token's lifetime is greater than 366 days."])
        self.assertEqual(gu.error_lines([]), [])


class Query(unittest.TestCase):
    def test_searches(self):
        q = gu.query(SINCE)
        self.assertEqual(q.count("search("), 4)
        self.assertIn(f"is:issue updated:>={SINCE} author:@me", q)
        self.assertNotIn("review-requested", q)


if __name__ == "__main__":
    unittest.main()
