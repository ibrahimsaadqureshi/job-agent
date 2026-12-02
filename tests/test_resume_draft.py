"""`resume init`: drafting the master resume from resume text. Invented resumes only."""

import json
import stat

import pytest

from jobagent import cli
from jobagent.llm import ProviderChain
from jobagent.llm.base import RateLimited
from jobagent.resume.draft import DraftError, build_draft_data, draft_master, parse_draft, write_master
from jobagent.resume.master import parse_master_yaml

RESUME = """The candidate
Backend Engineer
Northwind Labs | Remote | Mar 2022 - Present
- Built a billing API in Go serving 40 clients and handling
  invoices for every region
- Cut p95 latency by 30% with Redis caching
Blue Harbor | Junior Developer | Jun 2020 - Feb 2022
- Wrote integration tests for the REST APIs in Python
Projects
Tide Tracker: Wrote a React dashboard for tide data
Skills: Go, PostgreSQL, Python, Redis, React
Education
Riverside University, BSc Computer Science, 2017 - 2021
"""


def bullet(text, *skills):
    return {"text": text, "skills": list(skills)}


def reply(**overrides):
    data = {
        "experience": [
            {"employer": "Northwind Labs", "title": "Backend Engineer", "location": "Remote",
             "start": "Mar 2022", "end": "Present",
             "bullets": [
                 bullet("Built a billing API in Go serving 40 clients and handling invoices for every region", "Go"),
                 bullet("Cut p95 latency by 30% with Redis caching", "Redis", "Memcached"),
             ]},
            {"employer": "Blue Harbor", "title": "Junior Developer", "location": "",
             "start": "Jun 2020", "end": "Feb 2022",
             "bullets": [bullet("Wrote integration tests for the REST APIs in Python", "Python", "pytest")]},
        ],
        "projects": [{"name": "Tide Tracker", "start": "", "end": "",
                      "bullets": [bullet("Wrote a React dashboard for tide data", "React")]}],
        "skills": ["Go", "PostgreSQL", "Python", "Redis", "React"],
        "education": [{"school": "Riverside University", "degree": "BSc Computer Science",
                       "start": "2017", "end": "2021", "details": []}],
    }
    data.update(overrides)
    return json.dumps(data)


class Replying:
    def __init__(self, *replies, name="p", error=None):
        self.name = name
        self.replies = list(replies)
        self.error = error
        self.calls = 0

    def generate(self, prompt, *, schema=None, max_tokens=2048, temperature=0.2):
        self.calls += 1
        if self.error:
            raise self.error
        return self.replies.pop(0) if self.replies else ""


def test_parse_draft_builds_a_valid_master_with_code_made_ids():
    master, report = parse_draft(reply(), RESUME)
    assert [b for b in master.bullets] == ["northwind-labs-1", "northwind-labs-2", "blue-harbor-1", "tide-tracker-1"]
    assert master.experience[0].start == "Mar 2022" and master.experience[1].location == ""
    assert master.skills == ("Go", "PostgreSQL", "Python", "Redis", "React")
    # Memcached isn't in the bullet or the skills; pytest isn't either.
    assert master.bullets["northwind-labs-2"].skills == ("Redis",)
    assert master.bullets["blue-harbor-1"].skills == ("Python",)
    assert report.skills_dropped == 2 and report.bullets_dropped == 0


def test_invented_bullets_and_numbers_are_dropped():
    r = json.loads(reply())
    r["experience"][0]["bullets"].append(bullet("Led a team of 12 engineers to ship a mobile app", "Swift"))
    r["experience"][0]["bullets"].append(bullet("Cut p95 latency by 60% with Redis caching", "Redis"))
    master, report = parse_draft(json.dumps(r), RESUME)
    assert len(master.experience[0].bullets) == 2 and report.bullets_dropped == 2


def test_invented_skills_are_dropped():
    master, report = parse_draft(reply(skills=["Go", "Kubernetes", "go", "React"]), RESUME)
    assert master.skills == ("Go", "React") and report.skills_dropped == 3  # + Memcached, pytest tags


def test_contact_details_never_reach_the_draft():
    r = json.loads(reply())
    r["experience"][0]["bullets"].append(bullet("Email sam@example.com for the billing API in Go"))
    r["education"][0]["details"] = ["Portfolio: sam.example.com"]
    master, report = parse_draft(json.dumps(r), RESUME)
    assert "example" not in str(master) and report.bullets_dropped == 1


def test_unusable_reply_is_none():
    assert parse_draft("not json", RESUME) is None
    assert parse_draft(json.dumps({"experience": [], "projects": [], "skills": [], "education": []}), RESUME) is None


@pytest.mark.parametrize(
    "field, value",
    [("employer", "Southwind Labs"), ("title", "Staff Engineer"), ("start", "Mar 2019"), ("employer", "")],
)
def test_job_with_an_invented_or_missing_employer_title_or_start_is_left_out(field, value):
    r = json.loads(reply())
    r["experience"][0][field] = value
    data, report = build_draft_data(r, RESUME)
    assert [e["employer"] for e in data["experience"]] == ["Blue Harbor"]
    assert report.entries_dropped == 1 and report.bullets_dropped == 0


def test_invented_project_name_school_or_degree_leaves_the_entry_out():
    r = json.loads(reply())
    r["projects"][0]["name"] = "Wave Watcher"
    r["education"][0]["degree"] = "MSc Computer Science"
    data, report = build_draft_data(r, RESUME)
    assert data["projects"] == [] and data["education"] == [] and report.entries_dropped == 2


def test_invented_dates_locations_and_education_lines_are_dropped():
    r = json.loads(reply())
    r["experience"][0]["end"] = "Jan 2024"
    r["experience"][1]["location"] = "Berlin"
    r["education"][0]["end"] = "2015"
    r["education"][0]["details"] = ["First-class honours"]
    master, report = parse_draft(json.dumps(r), RESUME)
    assert master.experience[0].end == "" and master.experience[1].location == ""
    assert master.education[0].end == "" and master.education[0].details == ()
    assert master.experience[0].start == "Mar 2022" and master.education[0].start == "2017"
    assert report.fields_dropped == 4 and report.entries_dropped == 0


def test_draft_master_retries_then_falls_back():
    bad = Replying("nope", "still nope", name="a")
    good = Replying(reply(), name="b")
    master, _ = draft_master(ProviderChain([bad, good]), RESUME, template="{resume}")
    assert bad.calls == 2 and good.calls == 1 and master.counts()["bullets"] == 4


def test_draft_master_raises_when_nothing_works():
    with pytest.raises(DraftError):
        draft_master(ProviderChain([Replying(error=RateLimited("p: HTTP 429"))]), RESUME, template="{resume}")


def test_write_master_refuses_to_overwrite_and_is_owner_only(tmp_path):
    master, _ = parse_draft(reply(), RESUME)
    path = tmp_path / "sub" / "master_resume.yaml"
    write_master(path, master)
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    text = path.read_text(encoding="utf-8")
    assert text.startswith("# Master resume") and parse_master_yaml(text) == master
    with pytest.raises(FileExistsError):
        write_master(path, master)
    write_master(path, master, force=True)


# --- the CLI ---------------------------------------------------------------------------


@pytest.fixture
def cli_env(monkeypatch, tmp_path):
    path = tmp_path / "master_resume.yaml"
    provider = Replying(reply())
    monkeypatch.setattr(cli, "load_settings", lambda: cli.Settings(master_resume_path=str(path)))
    monkeypatch.setattr(cli.profile_mod, "load_profile", lambda settings, prefer_pdf=False: RESUME)
    monkeypatch.setattr(cli, "build_chain", lambda settings, no_llm: ProviderChain([provider]))
    return path, provider


def test_resume_init_writes_the_draft_and_prints_counts_only(cli_env, capsys):
    path, provider = cli_env
    assert cli.main(["resume", "init"]) == 0
    out = capsys.readouterr().out
    assert "2 experiences, 1 projects, 4 bullets, 5 skills, 1 education" in out
    assert "2 skills or skill tags, 0 jobs, projects or degrees" in out
    assert "Northwind" not in out and "billing" not in out and "Riverside" not in out
    assert parse_master_yaml(path.read_text(encoding="utf-8")).counts()["bullets"] == 4


def test_resume_init_refuses_to_overwrite_without_force(cli_env, capsys):
    path, provider = cli_env
    path.write_text("keep me", encoding="utf-8")
    assert cli.main(["resume", "init"]) == 2
    assert "--force" in capsys.readouterr().err
    assert path.read_text(encoding="utf-8") == "keep me" and provider.calls == 0
    assert cli.main(["resume", "init", "--force"]) == 0
    assert path.read_text(encoding="utf-8").startswith("# Master resume")


def test_resume_init_reports_a_failed_draft(cli_env, monkeypatch, capsys):
    path, _ = cli_env
    monkeypatch.setattr(cli, "build_chain", lambda settings, no_llm: ProviderChain([Replying("bad")]))
    assert cli.main(["resume", "init"]) == 2
    assert "usable" in capsys.readouterr().err and not path.exists()
