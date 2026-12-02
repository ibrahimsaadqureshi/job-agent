import csv
from datetime import date

import pytest

from fakes import make_job
from jobagent import cli
from jobagent.local import LocalTracker
from jobagent.models import SHEET_COLUMNS, Candidate, Category, TrackerRow, Verdict


def row(n):
    c = Candidate(job=make_job(n), verdict=Verdict(keep=True, category=Category.STACK))
    return TrackerRow.from_candidate(c, date(2026, 11, 25))


def test_local_tracker_persists_rows_and_seen_ids(tmp_path):
    t = LocalTracker(tmp_path, persist=True, out=lambda _: None)
    t.append([row(1), row(2)])
    t.append([row(3)])
    assert t.seen_ids() == {row(1).id, row(2).id, row(3).id}
    with (tmp_path / "rows.csv").open(encoding="utf-8") as f:
        lines = list(csv.reader(f))
    assert tuple(lines[0]) == SHEET_COLUMNS
    assert len(lines) == 4


def test_dry_run_tracker_reads_but_never_writes(tmp_path):
    t = LocalTracker(tmp_path, persist=False, out=lambda _: None)
    t.append([row(1)])
    assert not (tmp_path / "rows.csv").exists()
    assert t.seen_ids() == set()


@pytest.fixture
def isolated_state(tmp_path, monkeypatch):
    monkeypatch.setattr(cli, "STATE_DIR", tmp_path)
    monkeypatch.setattr(cli, "load_settings", lambda: cli.Settings())


def test_cli_dry_run_with_no_sources(isolated_state, capsys, monkeypatch):
    monkeypatch.setattr(cli.source_registry, "ALL_SOURCES", [])  # no network in tests
    assert cli.main(["run", "--dry-run", "--no-llm"]) == 0
    out = capsys.readouterr().out
    assert "mode=dry-run sources=0 llm=off" in out
    assert "fetched=0" in out


def test_cli_production_mode_explains_what_is_missing(isolated_state, capsys):
    assert cli.main(["run", "--no-llm"]) == 2
    err = capsys.readouterr().err
    for name in ("GOOGLE_SERVICE_ACCOUNT_JSON", "SHEET_ID", "SLACK_BOT_TOKEN", "SLACK_CHANNEL_ID", "SLACK_WEBHOOK_URL"):
        assert name in err


PROD = dict(google_service_account_json="{}", sheet_id="sheet123", slack_webhook_url="https://hooks.example/SECRET")


@pytest.fixture
def production(isolated_state, monkeypatch):
    """Production mode with every external piece faked."""
    from fakes import CapturingNotifier, FakeScorer, FakeSource, MemoryTracker

    jobs = [make_job(n, title=f"Junior React Developer {n}") for n in range(1, 4)]
    env = type("Env", (), {})()
    env.jobs = jobs
    env.notifier = CapturingNotifier()
    env.tracker = MemoryTracker()
    env.scorer = FakeScorer({j.id: 80 for j in jobs})
    monkeypatch.setattr(cli, "load_settings", lambda: cli.Settings(**PROD))
    monkeypatch.setattr(cli.source_registry, "get_sources", lambda names=None: [FakeSource("fake", jobs)])
    monkeypatch.setattr(cli, "build_chain", lambda settings, no_llm: None)
    monkeypatch.setattr(cli, "build_scorer", lambda settings, chain: env.scorer)
    monkeypatch.setattr(cli, "load_profile", lambda settings, no_llm: "The candidate")
    monkeypatch.setattr(cli, "build_tracker", lambda settings, mode: env.tracker)
    monkeypatch.setattr(cli, "build_notifier", lambda settings, mode: env.notifier)
    return env


def test_production_run_tracks_and_sends_with_sheet_link(production, capsys):
    assert cli.main(["run"]) == 0
    assert len(production.tracker.rows) == 3
    (digest,) = production.notifier.digests
    assert digest.sheet_url == "https://docs.google.com/spreadsheets/d/sheet123"
    out = capsys.readouterr().out
    assert "written=3" in out
    assert "Junior React" not in out  # production prints counts only
    assert "sheet123" not in out


def test_skip_sources_flag_leaves_a_source_out(production, monkeypatch, capsys):
    monkeypatch.setattr(cli, "load_settings", lambda: cli.Settings(**PROD, skip_sources=("fake",)))
    assert cli.main(["run"]) == 0
    assert production.tracker.rows == []
    assert "sources=0" in capsys.readouterr().out


def test_production_crash_sends_type_only_failure_and_exits_nonzero(production, capsys):
    class Boom(Exception):
        pass

    def broken_append(rows):
        raise Boom("secret detail https://hooks.example/SECRET")

    production.tracker.append = broken_append
    assert cli.main(["run"]) == 1
    assert production.notifier.failures == ["Boom"]
    err = capsys.readouterr().err
    assert "run failed (Boom)" in err
    assert "SECRET" not in err


def test_production_setup_error_is_reported_to_slack(production, monkeypatch, capsys):
    def no_profile(settings, no_llm):
        raise cli.SetupError("No profile: set CANDIDATE_PROFILE")

    monkeypatch.setattr(cli, "load_profile", no_profile)
    assert cli.main(["run"]) == 2
    assert production.notifier.failures == ["SetupError"]


def test_broken_slack_does_not_hide_the_original_error(production, capsys):
    def broken_send(digest):
        raise RuntimeError("slack down")

    def broken_failure(message):
        raise RuntimeError("still down")

    production.notifier.send = broken_send
    production.notifier.send_failure = broken_failure
    assert cli.main(["run"]) == 1
    err = capsys.readouterr().err
    assert "run failed (RuntimeError)" in err
    assert "could not be sent either" in err


def test_build_production_pieces(monkeypatch):
    from jobagent.sheet import SheetTracker
    from jobagent.slack import SlackNotifier

    with pytest.raises(cli.SetupError, match="GOOGLE_SERVICE_ACCOUNT_JSON"):
        cli.build_tracker(cli.Settings(sheet_id="x"), "production")
    with pytest.raises(cli.SetupError, match="not valid JSON"):
        cli.build_tracker(cli.Settings(sheet_id="x", google_service_account_json="{"), "production")
    good = '{"type": "service_account", "private_key": "k"}'
    assert isinstance(cli.build_tracker(cli.Settings(sheet_id="x", google_service_account_json=good), "production"), SheetTracker)
    n = cli.build_notifier(cli.Settings(slack_webhook_url="https://hooks.example/x"), "production")
    assert isinstance(n, SlackNotifier)
    assert n.labels["himalayas"] == "Himalayas"


def test_the_bot_is_used_when_token_and_channel_are_set(capsys):
    from jobagent.slack import SlackNotifier
    from jobagent.slack_bot import SlackBotNotifier

    bot = cli.Settings(slack_bot_token="xoxb-1", slack_channel_id="C1", slack_webhook_url="https://hooks.example/x")
    assert isinstance(cli.build_notifier(bot, "production"), SlackBotNotifier)
    half = cli.Settings(slack_bot_token="xoxb-1", slack_webhook_url="https://hooks.example/x")
    assert isinstance(cli.build_notifier(half, "production"), SlackNotifier)
    assert "SLACK_CHANNEL_ID is empty" in capsys.readouterr().err
    with pytest.raises(cli.SetupError, match="SLACK_BOT_TOKEN and SLACK_CHANNEL_ID"):
        cli.build_notifier(cli.Settings(slack_bot_token="xoxb-1"), "production")


def test_briefs_need_an_llm_a_top_n_and_in_production_the_bot():
    from jobagent.brief import LLMBriefer

    chain = cli.build_chain(cli.Settings(gemini_api_key="k"), no_llm=False)
    bot = cli.Settings(slack_bot_token="xoxb-1", slack_channel_id="C1")
    assert isinstance(cli.build_briefer(bot, chain, "production"), LLMBriefer)
    assert isinstance(cli.build_briefer(cli.Settings(), chain, "dry-run"), LLMBriefer)
    assert cli.build_briefer(cli.Settings(slack_webhook_url="https://hooks.example/x"), chain, "production") is None
    assert cli.build_briefer(cli.Settings(brief_top_n=0), chain, "dry-run") is None
    assert cli.build_briefer(bot, None, "production") is None


def test_setup_sheet_needs_its_settings(isolated_state, capsys):
    assert cli.main(["setup-sheet"]) == 2
    assert "SHEET_ID" in capsys.readouterr().err


def test_cli_rejects_unknown_source(isolated_state, capsys):
    assert cli.main(["run", "--dry-run", "--no-llm", "--sources", "indeed"]) == 2
    assert "unknown source" in capsys.readouterr().err


def test_build_chain_needs_a_provider_and_the_scorer_shares_it():
    with pytest.raises(cli.SetupError, match="GEMINI_API_KEY"):
        cli.build_chain(cli.Settings(), no_llm=False)
    assert cli.build_chain(cli.Settings(), no_llm=True) is None
    assert cli.build_scorer(cli.Settings(), None) is None
    chain = cli.build_chain(cli.Settings(gemini_api_key="k", github_token="t"), no_llm=False)
    assert chain.names == ["gemini", "gemini-backup", "github"]
    assert cli.build_scorer(cli.Settings(), chain).chain is chain


def test_cli_run_without_profile_fails_before_fetching(isolated_state, capsys, monkeypatch):
    monkeypatch.setattr(cli, "load_settings", lambda: cli.Settings(gemini_api_key="k"))
    assert cli.main(["run", "--dry-run"]) == 2
    assert "CANDIDATE_PROFILE" in capsys.readouterr().err


def test_cli_dry_run_prints_scores_reasons_and_drafts(isolated_state, capsys, monkeypatch):
    from fakes import FakeScorer, FakeSource

    jobs = [make_job(n, title=f"Junior React Developer {n}") for n in range(1, 4)]
    scorer = FakeScorer({jobs[0].id: 88, jobs[1].id: 40, jobs[2].id: 75})
    monkeypatch.setattr(cli.source_registry, "get_sources", lambda names=None: [FakeSource("fake", jobs)])
    monkeypatch.setattr(cli, "build_chain", lambda settings, no_llm: None)
    monkeypatch.setattr(cli, "build_scorer", lambda settings, chain: scorer)
    monkeypatch.setattr(cli, "load_profile", lambda settings, no_llm: "The candidate\nReact developer")
    assert cli.main(["run", "--dry-run"]) == 0
    out = capsys.readouterr().out
    assert f"reason {jobs[0].id}" in out
    assert "draft for Junior React Developer 1" in out
    assert "draft for Junior React Developer 2" not in out  # 40 is under the threshold
    assert sum(len(b) for b in scorer.scored_batches) == 3  # default limit (200) leaves all 3


# --- sync -------------------------------------------------------------------------------

SYNC = dict(google_service_account_json="{}", sheet_id="sheet123", slack_bot_token="xoxb-1", slack_channel_id="C1")


@pytest.fixture
def sync_env(isolated_state, monkeypatch):
    """`sync` with the Sheet and Slack faked: one recent job message with a ✅ on it."""
    from datetime import datetime, timezone

    from fakes import FakeReactions, MemorySheet

    today = datetime.now(timezone.utc).date().isoformat()
    env = type("Env", (), {})()
    env.sheet = MemorySheet([{"id": "job1", "date": today, "slack_ts": "1.0", "status": "new", "title": "Secret role"}])
    env.reader = FakeReactions({"1.0": ["white_check_mark"]})
    env.read_only = []
    monkeypatch.setattr(cli, "load_settings", lambda: cli.Settings(**SYNC))

    def build_sheet(settings, read_only=False):
        env.read_only.append(read_only)
        return env.sheet

    monkeypatch.setattr(cli, "build_sheet", build_sheet)
    monkeypatch.setattr(cli, "build_reaction_reader", lambda settings: env.reader)
    return env


def test_sync_writes_the_status_and_prints_counts_only(sync_env, capsys):
    assert cli.main(["sync"]) == 0
    out = capsys.readouterr().out
    assert sync_env.sheet.row("job1")["status"] == "applied" and sync_env.read_only == [False]
    assert "mode=production rows=1 checked=1 read_failed=0 changed=1 status_changed=1 written=1" in out
    assert "Secret role" not in out and "job1" not in out


def test_sync_dry_run_reads_with_a_read_only_sheet_and_writes_nothing(sync_env, capsys):
    assert cli.main(["sync", "--dry-run"]) == 0
    assert sync_env.sheet.batches == [] and sync_env.read_only == [True]
    assert "mode=dry-run rows=1 checked=1 read_failed=0 changed=1 status_changed=1 written=0" in capsys.readouterr().out


def test_sync_is_skipped_when_the_flag_is_off(sync_env, monkeypatch, capsys):
    monkeypatch.setattr(cli, "load_settings", lambda: cli.Settings(**SYNC, reaction_sync=False))
    assert cli.main(["sync"]) == 0
    assert sync_env.reader.read == [] and "off" in capsys.readouterr().out


def test_sync_explains_missing_settings(isolated_state, capsys):
    assert cli.main(["sync"]) == 2
    err = capsys.readouterr().err
    for name in ("GOOGLE_SERVICE_ACCOUNT_JSON", "SHEET_ID", "SLACK_BOT_TOKEN", "SLACK_CHANNEL_ID"):
        assert name in err


def test_a_failed_sync_exits_nonzero_with_the_error_type_only(sync_env, capsys):
    sync_env.sheet.fail_update = True
    assert cli.main(["sync"]) == 1
    err = capsys.readouterr().err
    assert "sync failed (RuntimeError)" in err and "sheet down" not in err


def test_sync_pieces_and_the_legend_follow_the_flag():
    from jobagent.sheet import SheetTracker
    from jobagent.slack_bot import SlackBotNotifier

    good = '{"type": "service_account", "private_key": "k"}'
    assert isinstance(cli.build_sheet(cli.Settings(sheet_id="x", google_service_account_json=good), read_only=True), SheetTracker)
    assert isinstance(cli.build_reaction_reader(cli.Settings(**SYNC)), SlackBotNotifier)
    with pytest.raises(cli.SetupError, match="SLACK_CHANNEL_ID"):
        cli.build_reaction_reader(cli.Settings(slack_bot_token="xoxb-1"))
    assert cli.build_notifier(cli.Settings(**SYNC), "production")._legend is True
    assert cli.build_notifier(cli.Settings(**SYNC, reaction_sync=False), "production")._legend is False
