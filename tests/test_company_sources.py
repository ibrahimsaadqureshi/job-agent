"""Company job-board sources (Greenhouse, Lever, Ashby): parsers, the remote rule,
the companies file and the per-board fetch loop. Fixtures are small and synthetic, shaped
like the live payloads checked on 2026-12-02. No network."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

import pytest

from fakes import FakeHttp
from jobagent import filters
from jobagent.sources import _boards, ashby, greenhouse, lever
from jobagent.sources._util import remote_location

FIXTURES = Path(__file__).parent / "fixtures"


def load_json(name: str):
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def titles(jobs):
    return [j.title for j in jobs]


def by_title(jobs, title):
    return next(j for j in jobs if j.title == title)


# --- the remote rule ------------------------------------------------------------------


@pytest.mark.parametrize(
    "places, remote, expected",
    [
        (["Home based - Worldwide"], None, "Home based - Worldwide"),  # text says remote
        (["Remote, United States"], None, "Remote, United States"),  # remote; the filter judges the region
        (["San Francisco, CA"], None, None),  # on-site outside Pakistan
        ([""], None, None),  # no location and no remote flag: treat as an office job
        (["Hybrid - Lahore, Pakistan"], None, "Hybrid - Lahore, Pakistan"),  # Pakistan, even on-site
        (["Karachi, Pakistan"], False, "Karachi, Pakistan"),
        (["London"], False, None),  # hybrid or on-site abroad
        (["Remote - London"], False, None),  # the structured flag beats the text
        (["Germany", "Poland", "Germany"], True, "Remote: Germany; Poland"),  # de-duplicated, marked remote
        (["Anywhere"], True, "Anywhere"),
        ([], True, "Remote"),
        (["Remote, EMEA", "Office Based - London, UK"], None, "Remote, EMEA; Office Based - London, UK"),
    ],
)
def test_remote_location(places, remote, expected):
    assert remote_location(places, remote) == expected


def test_mentions_pakistan_is_shared_with_the_filter():
    assert filters.mentions_pakistan("Remote - Islamabad & Lahore")
    assert not filters.mentions_pakistan("Remote, India")


# --- Greenhouse -----------------------------------------------------------------------


def test_greenhouse_parse():
    jobs = greenhouse.parse(load_json("greenhouse.json"), "acme", "Acme Inc")
    # on-site SF, the blank location and the job with no title are dropped
    assert titles(jobs) == ["Backend Engineer (Python)", "QA Engineer", "Site Reliability Engineer"]
    j = by_title(jobs, "Backend Engineer (Python)")
    assert j.source == "greenhouse"
    assert j.company == "Acme Inc"
    assert j.url == j.apply_url == "https://job-boards.greenhouse.io/acme/jobs/101"
    assert j.location == "Home based - Worldwide"
    assert j.location_restrictions == ()
    assert "Build & run our" in j.description and "Django" in j.description
    assert "<" not in j.description and "&amp;" not in j.description
    assert j.posted_at == datetime(2026, 11, 20, 15, 0, tzinfo=timezone.utc)
    assert j.tags == ("engineering",)
    assert j.source_id == "101"
    pk = by_title(jobs, "QA Engineer")
    assert pk.apply_url == "https://acme.example/careers?gh_jid=102"  # the company's own careers page
    assert pk.posted_at == datetime(2026, 11, 24, 8, 0, tzinfo=timezone.utc)  # updated_at fallback


def test_greenhouse_jobs_pass_the_location_filter_as_expected():
    jobs = greenhouse.parse(load_json("greenhouse.json"), "acme", "Acme")
    rules = {j.title: filters.location_rule(j) for j in jobs}
    assert rules == {"Backend Engineer (Python)": "worldwide", "QA Engineer": "pakistan", "Site Reliability Engineer": None}


def test_greenhouse_rejects_a_payload_without_jobs():
    with pytest.raises(ValueError):
        greenhouse.parse({"error": "not found"}, "acme", "Acme")


# --- Lever ----------------------------------------------------------------------------


def test_lever_parse():
    jobs = lever.parse(load_json("lever.json"), "acme", "Acme")
    # hybrid London and the posting with no link are dropped; malformed items skipped
    assert titles(jobs) == ["Full Stack Developer", "Software Engineer", "DevOps Engineer", "Integration Engineer"]
    j = by_title(jobs, "Full Stack Developer")
    assert j.source == "lever"
    assert j.company == "Acme"
    assert j.url == "https://jobs.lever.co/acme/a1"
    assert j.apply_url == "https://jobs.lever.co/acme/a1/apply"
    assert j.location == "Anywhere"
    assert "Join our web team." in j.description and "Requirements" in j.description
    assert "React" in j.description and "We hire worldwide." in j.description
    assert "<li>" not in j.description
    assert j.salary == "$40k-$60k / year"
    assert j.posted_at == datetime.fromtimestamp(1795000000, tz=timezone.utc)
    assert "engineering" in j.tags and "web" in j.tags
    assert by_title(jobs, "Software Engineer").location == "Pakistan, Islamabad"  # on-site, but in Pakistan
    assert by_title(jobs, "DevOps Engineer").location == "Remote: Bangalore, India; Pune, India"
    assert by_title(jobs, "Integration Engineer").location == "Remote - EMEA"  # "unspecified": the text decides


def test_lever_rejects_a_payload_that_is_not_a_list():
    with pytest.raises(ValueError):
        lever.parse({"ok": False, "error": "Document not found"}, "acme", "Acme")


# --- Ashby ----------------------------------------------------------------------------


def test_ashby_parse():
    jobs = ashby.parse(load_json("ashby.json"), "acme", "Acme")
    # hybrid London and the unlisted job are dropped
    assert titles(jobs) == ["Automation Engineer (n8n)", "Software Engineer", "Support Engineer", "Mobile Developer"]
    j = by_title(jobs, "Automation Engineer (n8n)")
    assert j.source == "ashby"
    assert j.url == "https://jobs.ashbyhq.com/acme/b1"
    assert j.apply_url == "https://jobs.ashbyhq.com/acme/b1/application"
    assert j.location == "Remote, Global"
    assert j.salary == "$80K – $100K"
    assert j.description == "Build workflows."
    assert j.posted_at == datetime(2026, 11, 26, 16, 16, 41, 328000, tzinfo=timezone.utc)
    assert set(j.tags) == {"engineering", "automations"}
    sw = by_title(jobs, "Software Engineer")
    assert sw.location == "Remote: Germany; Poland"
    assert sw.salary == ""  # the company hides pay on its postings
    assert by_title(jobs, "Support Engineer").location == "Remote, APAC"
    assert by_title(jobs, "Mobile Developer").location == "Karachi, Pakistan"


def test_ashby_jobs_pass_the_location_filter_as_expected():
    jobs = ashby.parse(load_json("ashby.json"), "acme", "Acme")
    rules = {j.title: filters.location_rule(j) for j in jobs}
    assert rules == {
        "Automation Engineer (n8n)": "worldwide",
        "Software Engineer": None,  # remote, but only in Germany or Poland
        "Support Engineer": "asia",
        "Mobile Developer": "pakistan",
    }


# --- companies file and fetch loop ----------------------------------------------------


def test_companies_file_lists_every_system():
    for system in ("greenhouse", "lever", "ashby"):
        boards = _boards.load_companies(system)
        assert boards, system
        assert all(slug and name for slug, name in boards.items())


def test_load_companies_reads_a_custom_file(tmp_path):
    path = tmp_path / "companies.toml"
    path.write_text('[lever]\nacme = "Acme"\nblank = ""\n', encoding="utf-8")
    assert _boards.load_companies("lever", path) == {"acme": "Acme"}
    assert _boards.load_companies("ashby", path) == {}


def test_fetch_skips_a_failing_company_and_keeps_the_rest():
    http = FakeHttp({
        "https://boards-api.greenhouse.io/v1/boards/acme/": load_json("greenhouse.json"),
        "https://boards-api.greenhouse.io/v1/boards/broken/": ConnectionError("down"),
        "https://boards-api.greenhouse.io/v1/boards/gone/": 404,
    })
    src = greenhouse.GreenhouseSource(boards={"broken": "Broken", "acme": "Acme", "gone": "Gone"}, pause=0)
    jobs = src.fetch(http)
    assert len(jobs) == 3
    assert {j.company for j in jobs} == {"Acme"}
    assert len(http.calls) == 3
    assert http.calls[1] == "https://boards-api.greenhouse.io/v1/boards/acme/jobs?content=true"


def test_fetch_raises_when_every_company_fails():
    http = FakeHttp({"https://api.lever.co/": 500})
    src = lever.LeverSource(boards={"a": "A", "b": "B"}, pause=0)
    with pytest.raises(RuntimeError):
        src.fetch(http)


def test_fetch_with_no_companies_returns_nothing():
    http = FakeHttp({})
    assert ashby.AshbySource(boards={}, pause=0).fetch(http) == []
    assert http.calls == []


def test_board_urls():
    assert lever.board_url("acme") == "https://api.lever.co/v0/postings/acme?mode=json"
    assert ashby.board_url("kraken.com") == (
        "https://api.ashbyhq.com/posting-api/job-board/kraken.com?includeCompensation=true"
    )
