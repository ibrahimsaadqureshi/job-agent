import logging
from datetime import date

import pytest

from fakes import FakeReactions, MemorySheet
from jobagent.interfaces import ReactionReader, StatusTracker
from jobagent.sync import sync

TODAY = date(2026, 12, 2)


def r(n, *, day="2026-12-01", ts=None, status="new", seen=""):
    return {"id": f"id{n}", "date": day, "slack_ts": f"{n}.0" if ts is None else ts, "status": status,
            "reactions_seen": seen, "title": f"Secret title {n}"}


class Hook:
    def __init__(self, fail_ids=()):
        self.calls = []
        self.fail_ids = set(fail_ids)

    def __call__(self, row, old, new):
        if row["id"] in self.fail_ids:
            raise RuntimeError("hook broke")
        self.calls.append((row["id"], old, new))


def test_fakes_match_the_protocols():
    assert isinstance(MemorySheet(), StatusTracker) and isinstance(FakeReactions(), ReactionReader)


def test_a_check_mark_marks_the_row_applied_in_one_batch_and_fires_the_hook():
    sheet = MemorySheet([r(1), r(2)])
    hook = Hook()
    stats = sync(sheet, FakeReactions({"1.0": ["white_check_mark"]}), today=TODAY, on_status_change=hook)
    assert sheet.row("id1")["status"] == "applied" and sheet.row("id1")["reactions_seen"] == "applied"
    assert sheet.batches == [{"id1": {"status": "applied", "reactions_seen": "applied"}}]
    assert hook.calls == [("id1", "new", "applied")]
    assert (stats.checked, stats.changed, stats.status_changed, stats.written) == (2, 1, 1, 1)


def test_nothing_changed_means_no_write_at_all():
    sheet = MemorySheet([r(1, status="applied", seen="applied")])
    stats = sync(sheet, FakeReactions({"1.0": ["white_check_mark"]}), today=TODAY)
    assert sheet.batches == [] and stats.written == 0


def test_a_status_edited_by_hand_is_not_undone_by_the_next_sync():
    sheet = MemorySheet([r(1)])
    reader = FakeReactions({"1.0": ["white_check_mark"]})
    sync(sheet, reader, today=TODAY)
    sheet.update({"id1": {"status": "rejected"}})  # the owner edits the Sheet
    sheet.batches.clear()
    sync(sheet, reader, today=TODAY)
    assert sheet.row("id1")["status"] == "rejected" and sheet.batches == []


def test_running_twice_writes_and_fires_once():
    sheet = MemorySheet([r(1)])
    reader = FakeReactions({"1.0": ["tada"]})
    hook = Hook()
    sync(sheet, reader, today=TODAY, on_status_change=hook)
    sync(sheet, reader, today=TODAY, on_status_change=hook)
    assert len(sheet.batches) == 1 and hook.calls == [("id1", "new", "offer")]


def test_a_request_emoji_only_records_the_set_and_fires_no_hook():
    sheet = MemorySheet([r(1, status="applied", seen="applied")])
    hook = Hook()
    stats = sync(sheet, FakeReactions({"1.0": ["white_check_mark", "page_facing_up"]}), today=TODAY, on_status_change=hook)
    assert sheet.batches == [{"id1": {"reactions_seen": "applied,resume"}}]  # status cell untouched
    assert hook.calls == [] and stats.status_changed == 0


def test_only_recent_rows_with_a_slack_message_are_read():
    rows = [r(1), r(2, ts=""), r(3, day="2026-11-02"), r(4, day="2026-11-01"), r(5, day="not a date")]
    reader = FakeReactions()
    stats = sync(MemorySheet(rows), reader, today=TODAY)
    assert reader.read == ["1.0", "3.0"]  # 30 days back, inclusive
    assert stats.rows == 5 and stats.checked == 2


def test_a_row_whose_reactions_cant_be_read_is_skipped_and_the_rest_still_sync(caplog):
    sheet = MemorySheet([r(1), r(2)])
    with caplog.at_level(logging.INFO):
        stats = sync(sheet, FakeReactions({"2.0": ["-1"]}, fail_ts={"1.0"}), today=TODAY)
    assert sheet.row("id1")["status"] == "new" and sheet.row("id2")["status"] == "skipped"
    assert stats.read_failed == 1
    assert "RuntimeError" in caplog.text and "Secret title" not in caplog.text and "id1" not in caplog.text


def test_dry_run_reads_and_counts_but_writes_nothing_and_fires_nothing():
    sheet = MemorySheet([r(1)])
    hook = Hook()
    stats = sync(sheet, FakeReactions({"1.0": ["microphone"]}), today=TODAY, write=False, on_status_change=hook)
    assert sheet.batches == [] and hook.calls == []
    assert (stats.changed, stats.status_changed, stats.written) == (1, 1, 0)


def test_a_failed_write_fires_no_hook_so_the_next_sync_retries():
    sheet = MemorySheet([r(1)], fail_update=True)
    hook = Hook()
    with pytest.raises(RuntimeError):
        sync(sheet, FakeReactions({"1.0": ["x"]}), today=TODAY, on_status_change=hook)
    assert hook.calls == []


def test_a_failing_hook_is_counted_and_the_others_still_run():
    sheet = MemorySheet([r(1), r(2)])
    hook = Hook(fail_ids={"id1"})
    stats = sync(sheet, FakeReactions({"1.0": ["x"], "2.0": ["x"]}), today=TODAY, on_status_change=hook)
    assert hook.calls == [("id2", "new", "rejected")] and stats.hook_failed == 1
