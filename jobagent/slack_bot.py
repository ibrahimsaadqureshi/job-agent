"""Slack digest through the Job Agent bot (v3): a header message, then a thread per top job.

- Header message: the date, the counts, one compact line per job at the threshold or above,
  and the Sheet link (slack.build_blocks with compact=True). With BRIEF_TOP_N=0 no job
  messages follow, so the header is the full v2 digest instead.
- Then each of the top BRIEF_TOP_N jobs as its own message (linked title, company, score,
  salary, "via <source>"), with two replies in its thread: the checked brief, and the draft
  note ready to copy.
- With the reaction sync on, the header ends with a one-line reaction legend (LEGEND), and
  reactions() reads a job message's reactions for `python -m jobagent sync`.
- send() returns {job id: message ts} for the job messages that went out, so the pipeline can
  record them in the Sheet's `slack_ts` column and later sessions can reply in the thread.
- Failure isolation: a failed header fails the send (the run then posts its failure notice).
  A failed job message or reply is counted, logged by error type and skipped.
- Same escaping and size limits as the webhook digest (slack.py). chat.postMessage and
  reactions.get with the bot token in the Authorization header; Retry-After is honoured on 429s.
- The token and the channel id are secrets here: never logged, never in error messages.
  Slack's own error codes (e.g. "not_in_channel") are safe and are passed on with a hint.
"""

from __future__ import annotations

import logging
import time
from typing import Callable

import requests

from jobagent.brief import render as render_brief
from jobagent.interfaces import Digest
from jobagent.models import Brief, Candidate
from jobagent.net import make_session
from jobagent.slack import (
    SlackError,
    _context,
    _cut,
    _section,
    build_blocks,
    digest_title,
    escape,
    job_text,
)

log = logging.getLogger("jobagent")

API_URL = "https://slack.com/api/chat.postMessage"
REACTIONS_URL = "https://slack.com/api/reactions.get"
# In the header when job messages follow and the reaction sync is on (sync.py).
LEGEND = "React to a job message: ✅ applied · 👎 skip · 🎤 interview · 📄 resume"
TIMEOUT_SECONDS = 20
MAX_RETRIES = 3  # on 429
MAX_WAIT = 60.0  # seconds; Slack asks for about a second per message per channel

HINTS = {
    "not_in_channel": "invite the bot to the channel: /invite @Job Agent",
    "channel_not_found": "check SLACK_CHANNEL_ID, and invite the bot to the channel",
    "invalid_auth": "check SLACK_BOT_TOKEN (the xoxb- Bot User OAuth Token)",
    "not_authed": "check SLACK_BOT_TOKEN (the xoxb- Bot User OAuth Token)",
    "token_revoked": "the bot token was revoked: reinstall the app and update SLACK_BOT_TOKEN",
    "account_inactive": "the bot token was revoked: reinstall the app and update SLACK_BOT_TOKEN",
    "missing_scope": "the app lacks a scope: reinstall it with the manifest's scopes",
}


def _safe_code(value: object) -> str:
    return "".join(ch for ch in str(value)[:40] if ch.isalnum() or ch == "_") or "unknown_error"


def _retry_after(resp) -> float:
    raw = str(resp.headers.get("Retry-After", "")).strip()
    return min(float(raw), MAX_WAIT) if raw.isdigit() else 1.0


class SlackBotNotifier:
    """Posts the digest with chat.postMessage, as the Job Agent bot."""

    def __init__(
        self,
        token: str,
        channel: str,
        *,
        labels: dict[str, str] | None = None,
        session: requests.Session | None = None,
        sleep: Callable[[float], None] = time.sleep,
        reaction_legend: bool = False,
    ):
        self._token = token
        self._legend = reaction_legend
        self._channel = channel
        self.labels = labels or {}
        self._session = session or make_session()
        self._sleep = sleep

    def __repr__(self) -> str:  # never show the token or the channel
        return "SlackBotNotifier(<token hidden>)"

    def _call(self, url: str, *, json: dict | None = None, form: dict | None = None) -> dict:
        """One Web API call (a JSON body, or a form for read methods). Returns Slack's reply.

        Raises SlackError with a safe message. Retry-After is honoured on 429s."""
        body = {"data": form} if form is not None else {"json": json}
        headers = {"Authorization": f"Bearer {self._token}"}
        for attempt in range(MAX_RETRIES + 1):
            try:
                resp = self._session.post(url, headers=headers, timeout=TIMEOUT_SECONDS, **body)
            except requests.RequestException as exc:
                raise SlackError(f"Could not reach Slack ({type(exc).__name__}).") from None
            if resp.status_code != 429 or attempt == MAX_RETRIES:
                break
            self._sleep(_retry_after(resp))
        if resp.status_code != 200:
            raise SlackError(f"Slack rejected the request (HTTP {resp.status_code}).")
        try:
            data = resp.json()
        except ValueError:
            raise SlackError("Slack sent a reply that isn't JSON.") from None
        if not isinstance(data, dict) or not data.get("ok"):
            code = _safe_code(data.get("error") if isinstance(data, dict) else "")
            hint = HINTS.get(code)
            raise SlackError(f"Slack rejected the request ({code})" + (f": {hint}." if hint else "."))
        return data

    def _post(self, text: str, blocks: list[dict] | None = None, thread_ts: str = "") -> str:
        """Post one message and return its ts."""
        body: dict = {"channel": self._channel, "text": text, "unfurl_links": False, "unfurl_media": False}
        if blocks:
            body["blocks"] = blocks
        if thread_ts:
            body["thread_ts"] = thread_ts
        ts = self._call(API_URL, json=body).get("ts")
        if not isinstance(ts, str) or not ts:
            raise SlackError("Slack didn't return the message's ts.")
        return ts

    def reactions(self, ts: str) -> list[str]:
        """Reaction names on message `ts` in the digest channel (reactions.get).

        Sent as a form, so the channel id never appears in a URL (and so in no retry log)."""
        data = self._call(REACTIONS_URL, form={"channel": self._channel, "timestamp": ts, "full": "true"})
        message = data.get("message")
        if not isinstance(message, dict):
            raise SlackError("Slack's reactions reply had no message.")
        return [str(r["name"]) for r in message.get("reactions") or [] if isinstance(r, dict) and r.get("name")]

    def _replies(self, c: Candidate, brief: Brief | None) -> list[tuple[str, list[dict]]]:
        replies = []
        if brief is not None:
            replies.append(("Fit brief", [_section(render_brief(brief, escape))]))
        draft = c.assessment.draft if c.assessment else ""
        if draft:
            replies.append(("Draft note", [_context("Draft note, ready to copy:"), _section(escape(draft))]))
        return replies

    def send(self, digest: Digest) -> dict[str, str]:
        # With no top jobs (BRIEF_TOP_N=0) nothing else is posted, so the header carries the
        # full v2 digest (reason, salary, source) instead of one line per job.
        legend = LEGEND if self._legend and digest.top else ""
        self._post(escape(digest_title(digest)), build_blocks(digest, self.labels, compact=bool(digest.top), legend=legend))
        posted: dict[str, str] = {}
        failed = 0
        for c in digest.top:
            title = escape(_cut(c.job.title, 150)) or "Untitled role"
            try:
                ts = self._post(f"{c.score}/100: {title}", [_section(job_text(c, self.labels))])
            except Exception as exc:  # one job's message must not stop the others
                failed += 1
                log.warning("slack: a top job message failed (%s)", type(exc).__name__)
                continue
            posted[c.job.id] = ts
            for text, blocks in self._replies(c, digest.briefs.get(c.job.id)):
                try:
                    self._post(text, blocks, thread_ts=ts)
                except Exception as exc:
                    failed += 1
                    log.warning("slack: a thread reply failed (%s)", type(exc).__name__)
        log.info("slack: header sent, %d of %d top jobs posted, %d failed", len(posted), len(digest.top), failed)
        return posted

    def send_failure(self, message: str) -> None:
        text = (
            f":warning: job-agent run failed ({escape(_cut(message, 200))}). "
            "Today's digest may be missing. Check the latest run log."
        )
        self._post(text)
        log.info("slack: failure notice sent")
