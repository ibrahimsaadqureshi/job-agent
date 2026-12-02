"""Each source's pure parser against a trimmed real response saved on 2026-11-25. No network."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

import pytest

from jobagent import filters, sources
from jobagent.interfaces import Source
from jobagent.sources import himalayas, hn
from jobagent.sources._util import fix_mojibake, format_salary, html_to_text

FIXTURES = Path(__file__).parent / "fixtures"


def load_json(name: str):
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def by_title(jobs, title):
    return next(j for j in jobs if j.title == title)


# --- registry -----------------------------------------------------------------------


def test_registry_order_and_protocol():
    # companies' own boards first, so dedupe keeps the direct apply link
    assert [s.name for s in sources.ALL_SOURCES] == ["greenhouse", "lever", "ashby", "hn", "himalayas"]
    for s in sources.ALL_SOURCES:
        assert isinstance(s, Source)
        assert s.label
    assert [s.name for s in sources.get_sources(["himalayas", "hn"])] == ["hn", "himalayas"]


# --- Himalayas ------------------------------------------------------------------------


def test_himalayas_parse():
    jobs = himalayas.parse(load_json("himalayas.json"))
    assert len(jobs) == 8
    assert all(j.source == "himalayas" and j.url.startswith("https://himalayas.app/") for j in jobs)

    pk = by_title(jobs, "Senior React Native & React Engineer PK")
    assert pk.company == "Wizdaa"
    assert pk.location == "Pakistan"
    assert pk.location_restrictions == ("Pakistan",)
    assert pk.posted_at == datetime(2026, 11, 19, 18, 7, 3, tzinfo=timezone.utc)
    assert "senior" in pk.tags
    assert "<" not in pk.description and pk.description

    many = next(j for j in jobs if j.company.startswith("PradeepIT"))
    assert many.location.endswith("countries incl. Pakistan")
    assert "Pakistan" in many.location_restrictions

    canonical = next(j for j in jobs if j.company == "Canonical")
    assert canonical.location == "Worldwide"
    assert canonical.location_restrictions == ()
    assert canonical.salary == "$48k-$70k / year"
    assert canonical.apply_url

    hourly = next(j for j in jobs if j.company == "Motu Novu LLC")
    assert hourly.salary == "$35-$50 / hour"


def test_himalayas_skips_malformed_and_rejects_bad_payload():
    payload = {"jobs": [{"title": "", "guid": "x"}, "junk", {"title": "Dev", "companyName": "A", "guid": "https://h/1"}]}
    assert [j.title for j in himalayas.parse(payload)] == ["Dev"]
    with pytest.raises(ValueError):
        himalayas.parse({"error": "nope"})


class _Resp:
    def __init__(self, data):
        self.data = data

    def raise_for_status(self):
        pass

    def json(self):
        return self.data


class _Session:
    def __init__(self, data):
        self.data = data
        self.calls = []

    def get(self, url, params=None):
        self.calls.append((url, params))
        return _Resp(self.data)


def test_himalayas_fetch_dedupes_by_guid_and_stops_on_short_page():
    session = _Session(load_json("himalayas.json"))  # 8 jobs: a short page, so one page per query
    src = himalayas.HimalayasSource(queries=("react", "python"), pause=0)
    jobs = src.fetch(session)
    assert len(jobs) == 8  # the same 8 every time, deduped
    assert len(session.calls) == 4  # 2 queries x 2 scopes, no second page
    assert {tuple(sorted(p)) for _, p in session.calls} == {("country", "q"), ("q", "worldwide")}


# --- HN Who is hiring -----------------------------------------------------------------


def test_hn_pick_thread():
    assert hn.pick_thread(load_json("hn_search.json")) == 50338728
    assert hn.pick_thread({"hits": [{"title": "Ask HN: Who wants to be hired?", "objectID": "1"}]}) is None


def test_hn_parse():
    jobs = hn.parse(load_json("hn_thread.json"))
    assert len(jobs) == 14  # the deleted comment is skipped
    sa = jobs[0]
    assert sa.company == "Simple Analytics"
    assert sa.title == "DevOps Engineer"
    assert sa.location == "REMOTE (worldwide, any timezone)"
    assert sa.url == "https://news.ycombinator.com/item?id=50338732"
    assert sa.apply_url == "https://www.simpleanalytics.com/jobs/devops"
    assert sa.description.startswith("Simple Analytics | DevOps Engineer")

    shepherd = next(j for j in jobs if j.company.startswith("Shepherd"))
    assert shepherd.title == hn.NO_ROLE
    assert shepherd.location == "ONSITE"

    posthog = next(j for j in jobs if j.company == "PostHog")
    assert posthog.location == "REMOTE (all remote); Hiring GMT-8 to GMT+2"

    mixrank = next(j for j in jobs if j.company.startswith("MixRank"))
    assert mixrank.location.startswith("100% Remote (Global)")
    assert len(mixrank.location) < 120  # run-on post text is cut off


@pytest.mark.parametrize(
    "line, expected",
    [
        ("Acme | Senior Backend Engineer | REMOTE (Worldwide) | Full-time", ("Acme", "Senior Backend Engineer", "REMOTE (Worldwide)")),
        ("Voluntas | Remote | Full Time | Software Engineer", ("Voluntas", "Software Engineer", "Remote")),
        ("Pond AI | San Francisco | Onsite | https://joinpond.ai", ("Pond AI", "See post", "Onsite")),
        ("DuckDuckGo - we are hiring", ("DuckDuckGo", "See post", "")),
        ("Fredrin | GTM Engineer | REMOTE (US) | Full-time | $130k + equity", ("Fredrin", "GTM Engineer", "REMOTE (US)")),
    ],
)
def test_hn_parse_header(line, expected):
    assert hn.parse_header(line) == expected


def test_hn_header_skips_update_paragraph():
    text = "UPDATE: roles filled.<p>Bridge | AI Consultant | REMOTE (US)<p>More text"
    assert hn.header_line(text) == "Bridge | AI Consultant | REMOTE (US)"


def _post(body: str) -> dict:
    return {"id": 7, "author": "someone", "created_at_i": 1764547200, "text": "Acme | Software Engineer | REMOTE (Worldwide)<p>" + body}


def test_hn_apply_link_skips_linkedin_and_yc_for_the_employer_site():
    job = hn.parse_comment(_post(
        '<a href="https:&#x2F;&#x2F;www.linkedin.com&#x2F;jobs&#x2F;view&#x2F;1">LinkedIn</a> or '
        '<a href="https:&#x2F;&#x2F;acme.com&#x2F;careers">our site</a>'
    ))
    assert job.apply_url == "https://acme.com/careers"


def test_hn_post_with_only_linkedin_or_yc_links_keeps_the_gated_link_for_the_filter():
    job = hn.parse_comment(_post(
        '<a href="https:&#x2F;&#x2F;www.ycombinator.com&#x2F;companies&#x2F;acme&#x2F;jobs">YC</a>'
    ))
    assert job.apply_url == "https://www.ycombinator.com/companies/acme/jobs"
    assert filters.evaluate(job).reason == filters.GATED_APPLY


def test_hn_post_with_no_links_has_no_apply_url():
    assert hn.parse_comment(_post("Email jobs at acme dot com")).apply_url == ""


# --- helpers --------------------------------------------------------------------------


def test_helpers():
    text = html_to_text("<p>Hello <b>world</b></p><p>Line&#x2F;two<br>three</p>")
    assert "<" not in text and "world" in text and "Line/two" in text and "three" in text
    assert html_to_text(None) == ""
    assert fix_mojibake("MÃ¼nchen") == "München"
    assert fix_mojibake("plain") == "plain"
    assert format_salary(0, 0) == ""
    assert format_salary(None, None, None, None) == ""
    assert format_salary(60000, 80000, "USD", "annual") == "$60k-$80k / year"
    assert format_salary(5000, 5000, "EUR", "monthly") == "€5k / month"
    assert format_salary(2500, 0, "PKR", "") == "PKR 2.5k"
