"""In-memory fakes for the pipeline's interfaces. Shared by all test files."""

from __future__ import annotations

from datetime import datetime, timezone

from jobagent.interfaces import Digest
from jobagent.models import SHEET_COLUMNS, Brief, Job, Requirement, TrackerRow


def make_job(n: int = 1, *, source: str = "fake", day: int = 1, **overrides) -> Job:
    fields = dict(
        source=source,
        url=f"https://jobs.example.com/{n}",
        title=f"Software Engineer {n}",
        company=f"Company {n}",
        location="Worldwide",
        description=f"Build things with TypeScript. Job {n}.",
        posted_at=datetime(2026, 11, day, tzinfo=timezone.utc),
    )
    fields.update(overrides)
    return Job(**fields)


class FakeSource:
    def __init__(self, name: str, jobs: list[Job] | None = None, error: Exception | None = None):
        self.name = name
        self.label = name.title()
        self.jobs = jobs or []
        self.error = error
        self.calls = 0

    def fetch(self, session):
        self.calls += 1
        if self.error:
            raise self.error
        return list(self.jobs)


class FakeScorer:
    """Scores from a fixed table: {job.id: score}. Unknown ids are left unscored."""

    def __init__(self, scores: dict[str, int], *, fail_score: bool = False, fail_draft_ids=()):
        self.scores = scores
        self.fail_score = fail_score
        self.fail_draft_ids = set(fail_draft_ids)
        self.scored_batches: list[list[str]] = []
        self.drafted: list[str] = []

    def score(self, jobs, profile):
        self.scored_batches.append([j.id for j in jobs])
        if self.fail_score:
            raise RuntimeError("llm down")
        return {j.id: (self.scores[j.id], f"reason {j.id}") for j in jobs if j.id in self.scores}

    def draft(self, job, profile, reason):
        if job.id in self.fail_draft_ids:
            raise RuntimeError("draft failed")
        self.drafted.append(job.id)
        return f"draft for {job.title}"


class FakeBriefer:
    """A fixed brief per job; ids in fail_ids raise."""

    def __init__(self, *, fail_ids=()):
        self.fail_ids = set(fail_ids)
        self.briefed: list[str] = []

    def brief(self, job, profile, reason):
        if job.id in self.fail_ids:
            raise RuntimeError("brief failed")
        self.briefed.append(job.id)
        return Brief(why=f"fits {job.title}", gap="no Go", requirements=(Requirement("TypeScript", "met", "built it"),))


class MemoryTracker:
    def __init__(self, seen: set[str] | None = None):
        self.seen = set(seen or ())
        self.rows: list[TrackerRow] = []
        self.marks: dict[str, dict[str, str]] = {}  # column -> {job id: value}

    def seen_ids(self) -> set[str]:
        return set(self.seen)

    def append(self, rows: list[TrackerRow]) -> None:
        self.rows.extend(rows)
        self.seen |= {r.id for r in rows}

    def mark(self, column: str, values: dict[str, str]) -> None:
        self.marks.setdefault(column, {}).update(values)


class MemorySheet:
    """StatusTracker fake: rows keyed by column name (missing columns are blank). Records
    every update batch; fail_update makes the write raise."""

    def __init__(self, rows: list[dict[str, str]] | None = None, *, fail_update: bool = False):
        self._rows = [{**{name: "" for name in SHEET_COLUMNS}, **r} for r in (rows or [])]
        self.fail_update = fail_update
        self.batches: list[dict[str, dict[str, str]]] = []

    def rows(self) -> list[dict[str, str]]:
        return [dict(r) for r in self._rows]

    def update(self, changes: dict[str, dict[str, str]]) -> None:
        if self.fail_update:
            raise RuntimeError("sheet down")
        self.batches.append({k: dict(v) for k, v in changes.items()})
        for r in self._rows:
            r.update(changes.get(r["id"], {}))

    def row(self, job_id: str) -> dict[str, str]:
        return next(dict(r) for r in self._rows if r["id"] == job_id)


class FakeReactions:
    """Reactions by message ts; a ts in fail_ts raises. Records every ts read."""

    def __init__(self, by_ts: dict[str, list[str]] | None = None, *, fail_ts=()):
        self.by_ts = by_ts or {}
        self.fail_ts = set(fail_ts)
        self.read: list[str] = []

    def reactions(self, ts: str) -> list[str]:
        self.read.append(ts)
        if ts in self.fail_ts:
            raise RuntimeError("message_not_found")
        return list(self.by_ts.get(ts, []))


class CapturingNotifier:
    def __init__(self):
        self.digests: list[Digest] = []
        self.failures: list[str] = []

    def send(self, digest: Digest) -> dict[str, str]:
        """Like the bot: each top job counts as posted, with a fake message ts."""
        self.digests.append(digest)
        return {c.job.id: f"{i}.0" for i, c in enumerate(digest.top)}

    def send_failure(self, message: str) -> None:
        self.failures.append(message)


class FakeResponse:
    def __init__(self, data: object, status: int = 200):
        self.data = data
        self.status_code = status

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")

    def json(self) -> object:
        return self.data


class FakeHttp:
    """Stands in for the shared requests.Session: answers by URL prefix, records every call.

    A value that is an Exception is raised; an int is returned as that HTTP status."""

    def __init__(self, routes: dict[str, object]):
        self.routes = routes
        self.calls: list[str] = []

    def get(self, url: str, params: dict | None = None) -> FakeResponse:
        self.calls.append(url)
        for prefix, value in self.routes.items():
            if url.startswith(prefix):
                if isinstance(value, Exception):
                    raise value
                if isinstance(value, int):
                    return FakeResponse(None, value)
                return FakeResponse(value)
        return FakeResponse(None, 404)
