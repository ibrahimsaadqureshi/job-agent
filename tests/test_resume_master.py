"""The master resume schema: loading and validation. All resumes here are invented."""

import pytest

from jobagent.config import Settings
from jobagent.resume.master import (
    MasterError,
    dump_master,
    load_master,
    parse_master,
    parse_master_yaml,
)

YAML = """
experience:
  - employer: Northwind Labs
    title: Backend Engineer
    location: Remote
    start: 2022-03
    end: Present
    bullets:
      - id: nw-api
        text: Built a billing API in Go serving 40 clients
        skills: [Go, PostgreSQL]
      - id: nw-cache
        text: Cut p95 latency by 30% with Redis caching
        skills: [Redis]
projects:
  - name: Tide Tracker
    bullets:
      - id: tide-1
        text: Wrote a React dashboard for tide data
        skills: [React]
skills: [Go, PostgreSQL, Docker]
education:
  - school: Riverside University
    degree: BSc Computer Science
    start: 2017
    end: 2021
"""


def data():
    import yaml

    return yaml.safe_load(YAML)


def test_parses_a_valid_master():
    m = parse_master_yaml(YAML)
    assert [e.employer for e in m.experience] == ["Northwind Labs"]
    job = m.experience[0]
    assert (job.title, job.start, job.end, job.location) == ("Backend Engineer", "2022-03", "Present", "Remote")
    assert [b.id for b in job.bullets] == ["nw-api", "nw-cache"]
    assert job.bullets[0].skills == ("Go", "PostgreSQL")
    assert m.projects[0].name == "Tide Tracker" and m.projects[0].start == ""
    assert m.skills == ("Go", "PostgreSQL", "Docker")
    assert m.education[0].start == "2017" and m.education[0].degree == "BSc Computer Science"
    assert set(m.bullets) == {"nw-api", "nw-cache", "tide-1"}


def test_vocabulary_is_skills_list_plus_bullet_skills():
    assert parse_master_yaml(YAML).vocabulary == frozenset({"Go", "PostgreSQL", "Docker", "Redis", "React"})


def test_dump_round_trips():
    m = parse_master_yaml(YAML)
    assert parse_master_yaml(dump_master(m)) == m


def test_counts():
    assert parse_master_yaml(YAML).counts() == {
        "experiences": 1, "projects": 1, "bullets": 3, "skills": 3, "education": 1
    }


def test_duplicate_bullet_ids_are_rejected():
    d = data()
    d["projects"][0]["bullets"][0]["id"] = "nw-api"
    with pytest.raises(MasterError, match="duplicate bullet id"):
        parse_master(d)


@pytest.mark.parametrize("bad_id", ["", "Has Space", "UPPER", None])
def test_bad_bullet_ids_are_rejected(bad_id):
    d = data()
    d["experience"][0]["bullets"][0]["id"] = bad_id
    with pytest.raises(MasterError, match=r"experience\[0\]\.bullets\[0\]\.id"):
        parse_master(d)


@pytest.mark.parametrize("field", ["employer", "title", "start"])
def test_required_experience_fields(field):
    d = data()
    del d["experience"][0][field]
    with pytest.raises(MasterError, match=rf"experience\[0\]\.{field}"):
        parse_master(d)


def test_unknown_top_level_key_is_rejected():
    d = data()
    d["experiance"] = []
    with pytest.raises(MasterError, match="experiance"):
        parse_master(d)


@pytest.mark.parametrize("key", ["name", "email", "phone", "contact", "links"])
def test_contact_keys_point_to_resume_contact(key):
    d = data()
    d[key] = "x"
    with pytest.raises(MasterError, match="RESUME_CONTACT"):
        parse_master(d)


def test_contact_details_inside_text_are_rejected_without_echoing_them():
    d = data()
    d["experience"][0]["bullets"][1]["text"] = "Reach me at sam@example.com"
    with pytest.raises(MasterError) as err:
        parse_master(d)
    assert "experience[0].bullets[1].text" in str(err.value)
    assert "sam@example.com" not in str(err.value)


def test_errors_never_echo_values():
    d = data()
    d["skills"] = "Secret Skill String"
    with pytest.raises(MasterError) as err:
        parse_master(d)
    assert "Secret" not in str(err.value)


def test_not_a_mapping():
    with pytest.raises(MasterError):
        parse_master_yaml("- just\n- a list\n")
    with pytest.raises(MasterError, match="not valid YAML"):
        parse_master_yaml("experience: [\n")


def test_needs_some_bullets():
    with pytest.raises(MasterError, match="no bullets"):
        parse_master({"skills": ["Go"]})


def test_load_prefers_master_resume_content(tmp_path):
    path = tmp_path / "m.yaml"
    path.write_text("skills: [Rust]\n", encoding="utf-8")
    m = load_master(Settings(master_resume=YAML, master_resume_path=str(path)))
    assert m.skills == ("Go", "PostgreSQL", "Docker")


def test_load_reads_the_file(tmp_path):
    path = tmp_path / "m.yaml"
    path.write_text(YAML, encoding="utf-8")
    assert load_master(Settings(master_resume_path=str(path))).skills[0] == "Go"


def test_load_missing_file_says_how_to_make_one(tmp_path):
    with pytest.raises(MasterError, match="resume init"):
        load_master(Settings(master_resume_path=str(tmp_path / "none.yaml")))
