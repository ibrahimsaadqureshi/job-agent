"""The resume code checker. Pure functions, invented resumes only."""

import pytest

from jobagent.resume.checker import check, numbers, rewording_ok, unknown_terms
from jobagent.resume.master import parse_master_yaml
from jobagent.resume.tailor import Pick, TailorReply

MASTER = parse_master_yaml(
    """
experience:
  - employer: Northwind Labs
    title: Backend Engineer
    start: 2022-03
    end: Present
    bullets:
      - id: nw-api
        text: Built a billing API in Go serving 40 clients
        skills: [Go, PostgreSQL]
      - id: nw-cache
        text: Cut p95 latency by 30% with Redis caching across 3 services
        skills: [Redis]
  - employer: Blue Harbor
    title: Junior Developer
    start: 2020-06
    end: 2022-02
    bullets:
      - id: bh-tests
        text: Wrote integration tests for the REST APIs in Python
        skills: [Python, pytest]
      - id: bh-docs
        text: Kept the onboarding docs current
projects:
  - name: Tide Tracker
    start: "2021"
    bullets:
      - id: tide-1
        text: Wrote a React dashboard for tide data
        skills: [React]
  - name: Quiet Notes
    bullets:
      - id: qn-1
        text: Built a note app with offline sync
skills: [Go, PostgreSQL, Python, Docker, React]
education:
  - school: Riverside University
    degree: BSc Computer Science
    start: 2017
    end: 2021
"""
)
NW_API = MASTER.bullets["nw-api"]
NW_CACHE = MASTER.bullets["nw-cache"]
VOCAB = MASTER.vocabulary


def reply(*picks, summary="", skills=()):
    return TailorReply(
        summary=summary,
        picks=tuple(p if isinstance(p, Pick) else Pick(p) for p in picks),
        skills=tuple(skills),
    )


# --- rewording rules -----------------------------------------------------------------


def test_light_rewording_with_known_terms_passes():
    assert rewording_ok("Designed and built a Go billing API used by 40 clients", NW_API, VOCAB)


def test_invented_skill_rejects_rewording():
    assert not rewording_ok("Built a billing API in Go on Kubernetes serving 40 clients", NW_API, VOCAB)


def test_invented_lowercase_tool_rejects_rewording():
    assert not rewording_ok("Built a billing API in Go with terraform serving 40 clients", NW_API, VOCAB)


def test_sentence_initial_known_tool_is_still_checked():
    assert not rewording_ok("Kafka-backed billing API in Go serving 40 clients", NW_API, VOCAB)
    assert not rewording_ok("Python billing API serving 40 clients", NW_CACHE, frozenset())


def test_master_vocabulary_term_is_allowed():
    # Docker is in the master skills list, so naming it is not an invented claim.
    assert rewording_ok("Built a billing API in Go and Docker serving 40 clients", NW_API, VOCAB)


def test_invented_company_or_proper_noun_rejects_rewording():
    assert not rewording_ok("Built a billing API in Go serving 40 clients including Google", NW_API, VOCAB)


def test_changed_number_rejects_rewording():
    assert not rewording_ok("Built a billing API in Go serving 50 clients", NW_API, VOCAB)
    assert not rewording_ok("Cut p95 latency by 45% with Redis caching across 3 services", NW_CACHE, VOCAB)


def test_new_number_rejects_rewording():
    assert not rewording_ok("Built a billing API in Go serving 40 clients and 2 teams", NW_API, VOCAB)


def test_number_words_count_as_numbers():
    assert rewording_ok("Cut p95 latency 30% using Redis caching in three services", NW_CACHE, VOCAB)
    assert not rewording_ok("Cut p95 latency 30% using Redis caching in five services", NW_CACHE, VOCAB)


def test_magnitude_words_need_the_source():
    assert not rewording_ok("Built a billing API in Go serving thousands of clients", NW_API, VOCAB)


@pytest.mark.parametrize(
    "bad",
    [
        "Cut p95 latency by sixty% with Redis caching across 3 services",
        "Cut p95 latency by ninety percent with Redis caching across 3 services",
        "Halved p95 latency with Redis caching across 3 services",
        "Cut p95 latency by 30% and doubled throughput with Redis caching across 3 services",
        "Cut p95 latency twice with Redis caching across 3 services",
    ],
)
def test_number_and_quantity_words_need_the_source(bad):
    assert not rewording_ok(bad, NW_CACHE, VOCAB)


@pytest.mark.parametrize(
    "bad",
    [
        "Cut p95 latency by 30% with Redis and spark across 3 services",  # lowercase, unlisted
        "Spark and Redis caching cut p95 latency by 30% across 3 services",  # sentence start
        "Cut p95 latency by 30% with Redis caching and machine learning across 3 services",
    ],
)
def test_invented_tool_rejects_rewording_however_it_is_written(bad):
    assert not rewording_ok(bad, NW_CACHE, VOCAB)


def test_summary_starting_with_an_invented_tool_is_dropped():
    out = check(MASTER, reply("nw-api", summary="Spark engineer building Go services."))
    assert out.summary == "" and out.report.summary_dropped


def test_changed_date_in_rewording_is_rejected():
    assert not rewording_ok("Since 2019, built a billing API in Go serving 40 clients", NW_API, VOCAB)


def test_plural_and_case_differences_are_tolerated():
    tests = MASTER.bullets["bh-tests"]
    assert rewording_ok("Wrote Python integration tests for each REST API", tests, VOCAB)


def test_much_longer_rewording_is_rejected():
    long = "Built a billing API in Go serving 40 clients " + "and it was very good work indeed " * 4
    assert not rewording_ok(long, NW_API, VOCAB)


def test_contact_details_in_rewording_are_rejected():
    assert not rewording_ok("Built a billing API in Go serving 40 clients, see go.example.com", NW_API, VOCAB)


# --- term and number helpers -----------------------------------------------------------


def test_unknown_terms_lists_words_not_in_the_source_vocabulary_or_common_words():
    assert unknown_terms("Led migration to GraphQL and k8s on AWS", "led a migration", frozenset()) == [
        "GraphQL", "k8s", "AWS"
    ]
    assert unknown_terms("Improved the build in three steps", "steps", frozenset()) == []
    assert unknown_terms("Built pipelines on spark", "built pipelines", frozenset({"Spark"})) == []


def test_numbers_normalises():
    assert numbers("Served 1,200 users, 30% faster, 2.5x, three teams") == {"1200", "30", "2.5", "3"}


# --- the whole check -----------------------------------------------------------------


def test_bullets_need_real_source_ids_and_no_duplicates():
    out = check(MASTER, reply("nw-api", "made-up", "nw-api", "tide-1"))
    assert [b.source_id for b in out.experience[0].bullets] == ["nw-api"]
    assert out.report.unknown_ids == 1 and out.report.duplicate_ids == 1
    assert [p.name for p in out.projects] == ["Tide Tracker"]


def test_bullet_order_follows_the_reply_within_each_entry():
    out = check(MASTER, reply("nw-cache", "bh-docs", "nw-api", "bh-tests"))
    assert [b.source_id for b in out.experience[0].bullets] == ["nw-cache", "nw-api"]
    assert [b.source_id for b in out.experience[1].bullets] == ["bh-docs", "bh-tests"]


def test_rejected_rewording_falls_back_to_the_original_text():
    out = check(MASTER, reply(Pick("nw-api", "Built a billing API in Go on Kubernetes for 400 clients")))
    bullet = out.experience[0].bullets[0]
    assert bullet.text == NW_API.text and not bullet.reworded
    assert out.report.rewordings_rejected == 1 and out.report.rewordings_kept == 0


def test_kept_rewording_is_used():
    out = check(MASTER, reply(Pick("nw-api", "Designed a Go billing API used by 40 clients")))
    bullet = out.experience[0].bullets[0]
    assert bullet.text == "Designed a Go billing API used by 40 clients" and bullet.reworded
    assert out.report.rewordings_kept == 1


def test_employer_title_dates_and_education_always_come_from_the_master():
    out = check(MASTER, reply("bh-tests"))
    nw, bh = out.experience
    assert (nw.name, nw.title, nw.start, nw.end) == ("Northwind Labs", "Backend Engineer", "2022-03", "Present")
    assert (bh.name, bh.title, bh.start, bh.end) == ("Blue Harbor", "Junior Developer", "2020-06", "2022-02")
    assert out.education == MASTER.education


def test_reply_with_changed_dates_cannot_change_them():
    # Extra keys such as a rewritten "experience" block are ignored by the parser, so the
    # dates can only come from the master.
    from jobagent.resume.tailor import parse_tailor

    parsed = parse_tailor(
        '{"summary": "", "bullets": [{"source_id": "nw-api", "rewording": ""}], "skills": [],'
        ' "experience": [{"employer": "Northwind Labs", "start": "2015-01", "end": "Present"}],'
        ' "education": [{"school": "Riverside University", "end": "2014"}]}'
    )
    out = check(MASTER, parsed)
    assert out.experience[0].start == "2022-03" and out.education[0].end == "2021"


def test_every_experience_entry_keeps_at_least_one_bullet():
    out = check(MASTER, reply("tide-1"))
    assert [e.name for e in out.experience] == ["Northwind Labs", "Blue Harbor"]
    assert [b.source_id for b in out.experience[1].bullets] == ["bh-tests"]


def test_summary_with_known_terms_is_kept():
    out = check(MASTER, reply("nw-api", summary="Backend engineer building Go and PostgreSQL services."))
    assert out.summary == "Backend engineer building Go and PostgreSQL services."
    assert not out.report.summary_dropped


def test_summary_with_invented_skill_is_dropped():
    out = check(MASTER, reply("nw-api", summary="Backend engineer with deep Kubernetes and Rust experience."))
    assert out.summary == "" and out.report.summary_dropped


def test_summary_with_invented_number_is_dropped():
    out = check(MASTER, reply("nw-api", summary="Backend engineer with 8 years of Go experience."))
    assert out.summary == "" and out.report.summary_dropped


def test_skills_order_keeps_master_spelling_drops_unknown_and_appends_the_rest():
    out = check(MASTER, reply("nw-api", skills=["react", "Kubernetes", "go", "React"]))
    assert out.skills == ("React", "Go", "PostgreSQL", "Python", "Docker")
    assert out.report.unknown_skills == 1


@pytest.mark.parametrize("bad", ["Python on Snowflake for 40 clients", "Billing API in Go for 41 clients"])
def test_report_counts_each_rejection(bad):
    out = check(MASTER, reply(Pick("nw-api", bad), Pick("nw-cache", "Cut p95 latency 30% with Redis caching across 3 services")))
    assert out.report.rewordings_rejected == 1 and out.report.rewordings_kept == 1
