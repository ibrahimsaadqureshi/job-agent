"""`python -m jobagent sync`: emoji reactions on the job messages -> the Sheet's status.

Pure orchestration; the Sheet and Slack arrive as arguments (interfaces.StatusTracker and
interfaces.ReactionReader), and the rules live in reactions.py.

1. Read the Sheet once.
2. For each row from the last SYNC_DAYS days that has a `slack_ts`, read its reactions. A row
   whose reactions can't be read is logged by error type and skipped; the next sync retries.
3. Write every change in one batched update by job id: `reactions_seen` always, `status`
   only when it differs from the Sheet's current one.
4. After the write succeeded, call on_status_change(row, old, new) for each status change.
   A failing hook is counted and skipped. A failed write fires no hook, so the next sync
   sees the same change again.

write=False (--dry-run) reads and counts but writes nothing and fires nothing. Logs are
counts and error types only: no job text, no ids, no Slack message text.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Callable

from jobagent import reactions as rx
from jobagent.interfaces import ReactionReader, StatusTracker

log = logging.getLogger("jobagent")

SYNC_DAYS = 30

StatusHook = Callable[[dict[str, str], str, str], None]


def on_status_change(row: dict[str, str], old: str, new: str) -> None:
    """Called once per status change, after it is saved in the Sheet. Nothing yet: later
    sessions plug in here (e.g. follow-up timing once a job is "applied")."""


@dataclass
class SyncStats:
    """Counts only, safe to print in public logs."""

    rows: int = 0  # rows in the Sheet
    checked: int = 0  # recent rows with a Slack message, whose reactions were read
    read_failed: int = 0
    changed: int = 0  # rows whose reactions moved since the last sync
    status_changed: int = 0
    written: int = 0  # rows written (0 on a dry run)
    hook_failed: int = 0


def _recent(row: dict[str, str], since: date) -> bool:
    try:
        return date.fromisoformat(row.get("date", "")[:10]) >= since
    except ValueError:
        return False


def sync(
    tracker: StatusTracker,
    reader: ReactionReader,
    *,
    today: date,
    days: int = SYNC_DAYS,
    write: bool = True,
    on_status_change: StatusHook = on_status_change,
) -> SyncStats:
    stats = SyncStats()
    rows = tracker.rows()
    stats.rows = len(rows)
    since = today - timedelta(days=days)
    changes: dict[str, dict[str, str]] = {}
    moved: list[tuple[dict[str, str], str, str]] = []
    for row in rows:
        if not row.get("slack_ts") or not _recent(row, since):
            continue
        stats.checked += 1
        try:
            names = reader.reactions(row["slack_ts"])
        except Exception as exc:  # one unreadable message must not stop the others
            stats.read_failed += 1
            log.warning("sync: could not read a message's reactions (%s)", type(exc).__name__)
            continue
        change = rx.decide(row.get("status", ""), row.get("reactions_seen", ""), names)
        if change is None:
            continue
        stats.changed += 1
        cells = {"reactions_seen": change.reactions_seen}
        if change.status != row.get("status", ""):
            cells["status"] = change.status
            moved.append((row, row.get("status", ""), change.status))
        changes[row["id"]] = cells
    stats.status_changed = len(moved)

    if write and changes:
        tracker.update(changes)
        stats.written = len(changes)
        for row, old, new in moved:
            try:
                on_status_change(row, old, new)
            except Exception as exc:
                stats.hook_failed += 1
                log.warning("sync: a status-change hook failed (%s)", type(exc).__name__)
    log.info(
        "sync: %d rows, %d checked, %d changed, %d status changes, %d written",
        stats.rows, stats.checked, stats.changed, stats.status_changed, stats.written,
    )
    return stats
