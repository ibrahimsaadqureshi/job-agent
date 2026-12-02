"""The seams of the pipeline.

Every external system sits behind one of these protocols, so the pipeline can run
end to end with local stand-ins (dry-run) or fakes (tests), and each piece can be
built and tested on its own.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol, runtime_checkable

import requests

from jobagent.models import Brief, Candidate, Job, RunStats, TrackerRow


@runtime_checkable
class Source(Protocol):
    """A job board. One module per source in jobagent/sources/."""

    name: str  # short key used in the Sheet's `source` column, e.g. "himalayas"
    label: str  # human name for attribution, e.g. "HN Who is hiring"

    def fetch(self, session: requests.Session) -> list[Job]:
        """Return the source's current postings, normalized.

        Raise on total failure (network down, bad payload); the pipeline logs the
        error and carries on with the other sources. Skip individual malformed
        items instead of raising.
        """
        ...


@runtime_checkable
class Scorer(Protocol):
    """Fit scoring and note drafting, backed by an LLM."""

    def score(self, jobs: list[Job], profile: str) -> dict[str, tuple[int, str]]:
        """Score jobs against the profile. Returns {job.id: (score 0-100, one-line reason)}.

        Jobs missing from the result are treated as unscored and retried next run.
        """
        ...

    def draft(self, job: Job, profile: str, reason: str) -> str:
        """Write a short tailored application note for one job."""
        ...


@runtime_checkable
class Briefer(Protocol):
    """The fit brief for a top job, backed by an LLM and checked against the profile."""

    def brief(self, job: Job, profile: str, reason: str) -> Brief:
        """Raise when no usable brief came back; the job is then posted without one."""
        ...


@runtime_checkable
class Tracker(Protocol):
    """The persistent job list (Google Sheet in production)."""

    def seen_ids(self) -> set[str]:
        """Ids of every job already recorded, for cross-run dedupe."""
        ...

    def append(self, rows: list[TrackerRow]) -> None:
        """Append new rows. Never edits existing rows."""
        ...

    def mark(self, column: str, values: dict[str, str]) -> None:
        """Set one marker column ({job id: value}) on rows already appended.

        Only marker columns (e.g. `slack_ts`), written after the action they record has
        succeeded, so a rerun can tell it already happened.
        """
        ...


@runtime_checkable
class StatusTracker(Protocol):
    """The tracker as the reaction sync sees it: read the rows, write back what changed."""

    def rows(self) -> list[dict[str, str]]:
        """Every tracked row, keyed by SHEET_COLUMNS name, in one read."""
        ...

    def update(self, changes: dict[str, dict[str, str]]) -> None:
        """Write {job id: {column: value}} on existing rows in one batch. Only `status` and
        the agent-owned marker columns; anything else raises before writing."""
        ...


@runtime_checkable
class ReactionReader(Protocol):
    """The emoji reactions on the job messages the bot posted (Slack in production)."""

    def reactions(self, ts: str) -> list[str]:
        """Reaction names (e.g. "white_check_mark") on the digest channel's message `ts`.

        Raise when they can't be read; the sync skips that row and tries again next time.
        """
        ...


@dataclass
class Digest:
    """What the daily message says, independent of the channel."""

    run_date: str
    sections: dict[str, list[Candidate]] = field(default_factory=dict)  # title -> jobs
    stats: RunStats = field(default_factory=RunStats)
    sheet_url: str = ""
    threshold: int = 70
    # The best few jobs, posted as their own message with a thread (Slack bot only), and
    # their checked briefs by job id. A top job without a brief is posted without one.
    top: list[Candidate] = field(default_factory=list)
    briefs: dict[str, Brief] = field(default_factory=dict)

    @property
    def is_empty(self) -> bool:
        return not any(self.sections.values())


@runtime_checkable
class Notifier(Protocol):
    """Delivers the daily digest (Slack in production)."""

    def send(self, digest: Digest) -> dict[str, str]:
        """Deliver the digest. Returns {job id: message ts} for each top job posted as its own
        message (Slack bot only; {} otherwise), so the pipeline can mark them in the Sheet."""
        ...

    def send_failure(self, message: str) -> None:
        """Short failure notice. Must not include job text, profile text or secrets."""
        ...
