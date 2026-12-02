import json
import logging

import pytest
import requests

from fakes import make_job
from jobagent.digest import build_digest
from jobagent.models import Assessment, Brief, Candidate, Category, Requirement, RunStats, Verdict
from jobagent.slack import SlackError
from jobagent.slack_bot import API_URL, LEGEND, REACTIONS_URL, SlackBotNotifier

TOKEN = "xoxb-SECRET-TOKEN"
CHANNEL = "C0SECRETCHAN"


class Resp:
    def __init__(self, status=200, data=None, headers=None):
        self.status_code = status
        self._data = {"ok": True, "ts": "1.0"} if data is None else data
        self.headers = headers or {}

    def json(self):
        if isinstance(self._data, Exception):
            raise self._data
        return self._data


class FakeSession:
    """Records every post. `plan` maps a post number (1-based) to a response or exception."""

    def __init__(self, plan=None):
        self.plan = plan or {}
        self.posts: list[dict] = []

    def post(self, url, headers=None, json=None, timeout=None, data=None):
        self.posts.append({"url": url, "headers": headers, "body": json, "form": data, "timeout": timeout})
        outcome = self.plan.get(len(self.posts))
        if isinstance(outcome, Exception):
            raise outcome
        return outcome or Resp(data={"ok": True, "ts": f"{len(self.posts)}.000"})


def cand(n, score, draft="draft note text", **job):
    j = make_job(n, **job)
    return Candidate(
        job=j,
        verdict=Verdict(keep=True, category=Category.STACK, location_rule="worldwide"),
        assessment=Assessment(j.id, score, f"reason {n}", draft),
    )


BRIEF = Brief(why="fits", gap="no Go", requirements=(Requirement("TypeScript", "met", "built it"),), highlight="Job Agent")


def digest(cands, top_n=3, briefs=None):
    d = build_digest(
        cands, RunStats(new=len(cands), scored=len(cands)), run_date="2026-12-01", threshold=70,
        max_jobs=12, sheet_url="https://docs.google.com/spreadsheets/d/abc", top_n=top_n,
    )
    d.briefs.update(briefs or {})
    return d


def notifier(session, sleep=None, **kw):
    return SlackBotNotifier(
        TOKEN, CHANNEL, labels={"fake": "Fake Board"}, session=session, sleep=sleep or (lambda s: None), **kw
    )


def text_of(post):
    return json.dumps(post["body"])


def test_header_then_each_top_job_with_brief_and_draft_in_its_thread():
    cands = [cand(n, s) for n, s in ((1, 95), (2, 90), (3, 85), (4, 80))]
    d = digest(cands, briefs={c.job.id: BRIEF for c in cands})
    session = FakeSession()
    posted = notifier(session).send(d)

    posts = session.posts
    assert len(posts) == 1 + 3 * 3
    assert all(p["url"] == API_URL for p in posts)
    assert all(p["headers"]["Authorization"] == f"Bearer {TOKEN}" for p in posts)
    assert all(p["body"]["channel"] == CHANNEL for p in posts)
    header = posts[0]["body"]
    assert "thread_ts" not in header
    assert "Software Engineer 4" in text_of(posts[0])  # every digest job is listed in the header
    assert "docs.google.com/spreadsheets" in text_of(posts[0])
    # job 1: its message, then the brief and the draft as replies to it
    job_msg, brief_reply, draft_reply = posts[1:4]
    assert "thread_ts" not in job_msg["body"] and "Software Engineer 1" in text_of(job_msg)
    assert "Fake Board" in text_of(job_msg)
    assert brief_reply["body"]["thread_ts"] == "2.000" and "Key requirements" in text_of(brief_reply)
    assert draft_reply["body"]["thread_ts"] == "2.000" and "draft note text" in text_of(draft_reply)
    assert posted == {cands[0].job.id: "2.000", cands[1].job.id: "5.000", cands[2].job.id: "8.000"}


def test_missing_brief_or_draft_skips_that_reply():
    a, b = cand(1, 95), cand(2, 90, draft="")
    session = FakeSession()
    notifier(session).send(digest([a, b], top_n=2))  # no briefs at all
    kinds = [("thread_ts" in p["body"], "draft note text" in text_of(p)) for p in session.posts]
    assert kinds == [(False, False), (False, False), (True, True), (False, False)]


def test_top_n_zero_sends_only_the_header_with_full_job_details():
    session = FakeSession()
    assert notifier(session).send(digest([cand(1, 95)], top_n=0)) == {}
    assert len(session.posts) == 1
    assert "reason 1" in text_of(session.posts[0])  # the v2 digest, not one-liners


def test_header_lists_jobs_in_one_line_when_top_jobs_get_their_own_messages():
    session = FakeSession()
    notifier(session).send(digest([cand(1, 95)], top_n=1))
    assert "reason 1" not in text_of(session.posts[0])


def test_the_header_and_job_message_link_to_the_apply_page():
    session = FakeSession()
    notifier(session).send(digest([cand(1, 95, apply_url="https://acme.example/careers/1")], top_n=1))
    header, job_msg = session.posts[0], session.posts[1]
    for post in (header, job_msg):
        assert "https://acme.example/careers/1" in text_of(post)
        assert "jobs.example.com" not in text_of(post)


def test_empty_day_still_sends_a_header():
    session = FakeSession()
    notifier(session).send(digest([]))
    assert len(session.posts) == 1 and "Nothing new" in text_of(session.posts[0])


def test_job_and_brief_text_is_escaped():
    evil = cand(1, 95, title="<!channel> Engineer", company="A&B <@U1>")
    brief = Brief(why="<!here> fits", gap="", requirements=(Requirement("<b>", "not_yet"),))
    session = FakeSession()
    notifier(session).send(digest([evil], briefs={evil.job.id: brief}))
    for post in session.posts:
        text = text_of(post)
        assert "<!channel>" not in text and "<!here>" not in text and "<@U1>" not in text


def test_a_failed_job_post_is_skipped_and_the_rest_still_go_out(caplog):
    cands = [cand(1, 95), cand(2, 90)]
    session = FakeSession(plan={2: Resp(data={"ok": False, "error": "msg_too_long"})})
    with caplog.at_level(logging.INFO, logger="jobagent"):
        posted = notifier(session).send(digest(cands, top_n=2))
    assert list(posted) == [cands[1].job.id]
    assert "1 failed" in caplog.text


def test_a_failed_reply_keeps_the_job_marked_as_posted():
    c = cand(1, 95)
    session = FakeSession(plan={3: requests.ConnectionError("down")})
    posted = notifier(session).send(digest([c], top_n=1, briefs={c.job.id: BRIEF}))
    assert posted == {c.job.id: "2.000"}
    assert len(session.posts) == 4  # the draft reply is still tried


def test_a_failed_header_fails_the_send():
    session = FakeSession(plan={1: Resp(data={"ok": False, "error": "not_in_channel"})})
    with pytest.raises(SlackError, match="invite"):
        notifier(session).send(digest([cand(1, 95)]))
    assert len(session.posts) == 1


@pytest.mark.parametrize(
    "error, hint",
    [("invalid_auth", "SLACK_BOT_TOKEN"), ("channel_not_found", "SLACK_CHANNEL_ID"), ("missing_scope", "scopes")],
)
def test_slack_errors_explain_the_fix(error, hint):
    session = FakeSession(plan={1: Resp(data={"ok": False, "error": error})})
    with pytest.raises(SlackError, match=hint):
        notifier(session).send_failure("boom")


def test_rate_limits_wait_for_retry_after_then_retry():
    waits = []
    session = FakeSession(plan={1: Resp(status=429, headers={"Retry-After": "7"})})
    notifier(session, sleep=waits.append).send_failure("x")
    assert waits == [7.0] and len(session.posts) == 2


def test_rate_limits_give_up_after_three_retries():
    session = FakeSession(plan={n: Resp(status=429, headers={"Retry-After": "1"}) for n in range(1, 10)})
    with pytest.raises(SlackError, match="429"):
        notifier(session).send_failure("x")
    assert len(session.posts) == 4


def test_errors_never_leak_the_token_or_channel(caplog):
    session = FakeSession(plan={1: requests.ConnectionError(f"https://slack.com?token={TOKEN}&channel={CHANNEL}")})
    with caplog.at_level(logging.DEBUG):
        with pytest.raises(SlackError) as info:
            notifier(session).send(digest([cand(1, 95)]))
    for text in (str(info.value), caplog.text, repr(notifier(session))):
        assert TOKEN not in text and CHANNEL not in text


def test_unreadable_or_odd_replies_are_errors():
    for resp in (Resp(status=500), Resp(data=ValueError("no json")), Resp(data={"ok": True})):
        with pytest.raises(SlackError):
            notifier(FakeSession(plan={1: resp})).send_failure("x")


def test_send_failure_is_short_and_has_no_blocks():
    session = FakeSession()
    notifier(session).send_failure("RuntimeError")
    body = session.posts[0]["body"]
    assert "RuntimeError" in body["text"] and "blocks" not in body and "thread_ts" not in body


# --- reaction legend -----------------------------------------------------------------


def plain(post):
    return json.dumps(post["body"], ensure_ascii=False)


def test_the_header_explains_the_reactions_when_job_messages_follow():
    session = FakeSession()
    notifier(session, reaction_legend=True).send(digest([cand(1, 95)]))
    assert LEGEND in plain(session.posts[0]) and LEGEND not in plain(session.posts[1])


def test_no_legend_when_reaction_sync_is_off_or_no_job_messages_follow():
    for kw, top_n in (({"reaction_legend": False}, 3), ({"reaction_legend": True}, 0)):
        session = FakeSession()
        notifier(session, **kw).send(digest([cand(1, 95)], top_n=top_n))
        assert LEGEND not in plain(session.posts[0])


# --- reading reactions ---------------------------------------------------------------


def reactions_reply(*names):
    return Resp(data={"ok": True, "type": "message", "message": {"reactions": [{"name": n, "count": 1} for n in names]}})


def test_reactions_reads_the_message_in_the_digest_channel():
    session = FakeSession(plan={1: reactions_reply("white_check_mark", "-1::skin-tone-2")})
    assert notifier(session).reactions("123.456") == ["white_check_mark", "-1::skin-tone-2"]
    post = session.posts[0]
    assert post["url"] == REACTIONS_URL and post["headers"] == {"Authorization": f"Bearer {TOKEN}"}
    assert post["form"] == {"channel": CHANNEL, "timestamp": "123.456", "full": "true"}  # not in the URL


def test_a_message_without_reactions_has_none():
    session = FakeSession(plan={1: Resp(data={"ok": True, "message": {"ts": "1.0"}})})
    assert notifier(session).reactions("1.0") == []


def test_reading_reactions_waits_for_retry_after_on_rate_limits():
    waits = []
    session = FakeSession(plan={1: Resp(status=429, headers={"Retry-After": "3"}), 2: reactions_reply("tada")})
    assert notifier(session, sleep=waits.append).reactions("1.0") == ["tada"]
    assert waits == [3.0]


def test_reaction_read_errors_are_safe():
    for resp in (Resp(data={"ok": False, "error": "message_not_found"}), Resp(data={"ok": True}), Resp(status=500)):
        with pytest.raises(SlackError) as info:
            notifier(FakeSession(plan={1: resp})).reactions("1.0")
        assert TOKEN not in str(info.value) and CHANNEL not in str(info.value)


def test_the_bot_is_the_syncs_reaction_reader():
    from jobagent.interfaces import ReactionReader

    assert isinstance(notifier(FakeSession()), ReactionReader)
