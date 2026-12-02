"""The master resume: every claim a tailored resume may make, in one YAML file.

    experience:
      - employer: Northwind Labs
        title: Backend Engineer
        location: Remote            # optional
        start: 2022-03
        end: Present                # optional
        bullets:
          - id: nw-api              # unique, lowercase letters, digits, - and _
            text: Built a billing API in Go serving 40 clients
            skills: [Go, PostgreSQL] # the skills this bullet shows
    projects:                       # same layout, with name instead of employer/title
      - name: Tide Tracker
        bullets: [...]
    skills: [Go, PostgreSQL, Docker]
    education:
      - school: Riverside University
        degree: BSc Computer Science
        start: 2017                 # optional
        end: 2021                   # optional
        details: [Dean's list]      # optional

No contact details: they live in the RESUME_CONTACT secret and are added only when a
resume is rendered. Locally the file at `settings.master_resume_path` is read; in CI the
MASTER_RESUME secret holds the same YAML. Error messages name the field, never its value.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

import yaml

from jobagent.config import Settings
from jobagent.profile import has_contact


class MasterError(ValueError):
    """The master resume is missing or invalid. The message names fields, never values."""


@dataclass(frozen=True)
class Bullet:
    id: str
    text: str
    skills: tuple[str, ...] = ()


@dataclass(frozen=True)
class Experience:
    employer: str
    title: str
    start: str
    end: str = ""
    location: str = ""
    bullets: tuple[Bullet, ...] = ()


@dataclass(frozen=True)
class Project:
    name: str
    start: str = ""
    end: str = ""
    bullets: tuple[Bullet, ...] = ()


@dataclass(frozen=True)
class Education:
    school: str
    degree: str
    start: str = ""
    end: str = ""
    details: tuple[str, ...] = ()


@dataclass(frozen=True)
class Master:
    experience: tuple[Experience, ...] = ()
    projects: tuple[Project, ...] = ()
    skills: tuple[str, ...] = ()
    education: tuple[Education, ...] = ()

    @property
    def bullets(self) -> dict[str, Bullet]:
        """Every bullet by id, experience first, in file order."""
        out: dict[str, Bullet] = {}
        for entry in (*self.experience, *self.projects):
            for b in entry.bullets:
                out[b.id] = b
        return out

    @property
    def vocabulary(self) -> frozenset[str]:
        """The skill and tool terms the master claims: the skills list plus every bullet's skills."""
        terms = set(self.skills)
        for b in self.bullets.values():
            terms.update(b.skills)
        return frozenset(terms)

    def counts(self) -> dict[str, int]:
        return {
            "experiences": len(self.experience),
            "projects": len(self.projects),
            "bullets": len(self.bullets),
            "skills": len(self.skills),
            "education": len(self.education),
        }


TOP_LEVEL = ("experience", "projects", "skills", "education")
CONTACT_KEYS = frozenset({"name", "email", "phone", "contact", "contacts", "links", "linkedin", "github", "website", "address"})
BULLET_ID = re.compile(r"[a-z0-9][a-z0-9_-]{0,39}")


def _text(value: object, where: str, *, required: bool = True) -> str:
    if value is None or value == "":
        if required:
            raise MasterError(f"{where} is missing")
        return ""
    if isinstance(value, bool) or not isinstance(value, (str, int, float)) and not hasattr(value, "isoformat"):
        raise MasterError(f"{where} must be text")
    text = str(value).strip()
    if required and not text:
        raise MasterError(f"{where} is missing")
    if has_contact(text):
        raise MasterError(f"{where} looks like it holds contact details; they belong in RESUME_CONTACT")
    return text


def _texts(value: object, where: str) -> tuple[str, ...]:
    if value is None:
        return ()
    if not isinstance(value, list):
        raise MasterError(f"{where} must be a list")
    return tuple(_text(v, f"{where}[{i}]") for i, v in enumerate(value))


def _mapping(value: object, where: str, allowed: tuple[str, ...]) -> dict:
    if not isinstance(value, dict):
        raise MasterError(f"{where} must be a mapping")
    unknown = sorted(str(k) for k in value if k not in allowed)
    if unknown:
        raise MasterError(f"{where} has unknown keys: {', '.join(unknown)} (allowed: {', '.join(allowed)})")
    return value


def _list(value: object, where: str) -> list:
    if value is None:
        return []
    if not isinstance(value, list):
        raise MasterError(f"{where} must be a list")
    return value


def _bullets(value: object, where: str) -> tuple[Bullet, ...]:
    out = []
    for i, item in enumerate(_list(value, where)):
        at = f"{where}[{i}]"
        d = _mapping(item, at, ("id", "text", "skills"))
        bullet_id = d.get("id")
        if not isinstance(bullet_id, str) or not BULLET_ID.fullmatch(bullet_id):
            raise MasterError(f"{at}.id must be lowercase letters, digits, - or _ (up to 40)")
        out.append(Bullet(id=bullet_id, text=_text(d.get("text"), f"{at}.text"), skills=_texts(d.get("skills"), f"{at}.skills")))
    return tuple(out)


def parse_master(data: object) -> Master:
    """Validate parsed YAML into a Master. Raises MasterError."""
    if not isinstance(data, dict):
        raise MasterError("the master resume must be a mapping with experience, projects, skills, education")
    contact = sorted(str(k) for k in data if str(k).lower() in CONTACT_KEYS)
    if contact:
        raise MasterError(f"remove {', '.join(contact)}: contact details belong in RESUME_CONTACT, not the master resume")
    _mapping(data, "the master resume", TOP_LEVEL)

    experience = []
    for i, item in enumerate(_list(data.get("experience"), "experience")):
        at = f"experience[{i}]"
        d = _mapping(item, at, ("employer", "title", "location", "start", "end", "bullets"))
        experience.append(
            Experience(
                employer=_text(d.get("employer"), f"{at}.employer"),
                title=_text(d.get("title"), f"{at}.title"),
                start=_text(d.get("start"), f"{at}.start"),
                end=_text(d.get("end"), f"{at}.end", required=False),
                location=_text(d.get("location"), f"{at}.location", required=False),
                bullets=_bullets(d.get("bullets"), f"{at}.bullets"),
            )
        )

    projects = []
    for i, item in enumerate(_list(data.get("projects"), "projects")):
        at = f"projects[{i}]"
        d = _mapping(item, at, ("name", "start", "end", "bullets"))
        projects.append(
            Project(
                name=_text(d.get("name"), f"{at}.name"),
                start=_text(d.get("start"), f"{at}.start", required=False),
                end=_text(d.get("end"), f"{at}.end", required=False),
                bullets=_bullets(d.get("bullets"), f"{at}.bullets"),
            )
        )

    education = []
    for i, item in enumerate(_list(data.get("education"), "education")):
        at = f"education[{i}]"
        d = _mapping(item, at, ("school", "degree", "start", "end", "details"))
        education.append(
            Education(
                school=_text(d.get("school"), f"{at}.school"),
                degree=_text(d.get("degree"), f"{at}.degree"),
                start=_text(d.get("start"), f"{at}.start", required=False),
                end=_text(d.get("end"), f"{at}.end", required=False),
                details=_texts(d.get("details"), f"{at}.details"),
            )
        )

    master = Master(
        experience=tuple(experience),
        projects=tuple(projects),
        skills=_texts(data.get("skills"), "skills"),
        education=tuple(education),
    )
    seen: set[str] = set()
    for entry in (*master.experience, *master.projects):
        for b in entry.bullets:
            if b.id in seen:
                raise MasterError(f"duplicate bullet id: {b.id}")
            seen.add(b.id)
    if not seen:
        raise MasterError("the master resume has no bullets")
    return master


def parse_master_yaml(text: str) -> Master:
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        mark = getattr(exc, "problem_mark", None)
        where = f" (line {mark.line + 1})" if mark is not None else ""
        raise MasterError(f"the master resume is not valid YAML{where}") from None
    return parse_master(data)


def master_path(settings: Settings) -> Path:
    return Path(settings.master_resume_path).expanduser()


def load_master(settings: Settings) -> Master:
    """The master resume: MASTER_RESUME if set (CI), else the local file."""
    if settings.master_resume:
        return parse_master_yaml(settings.master_resume)
    path = master_path(settings)
    if not path.exists():
        raise MasterError(
            "No master resume: run `python -m jobagent resume init`, or set MASTER_RESUME."
        )
    return parse_master_yaml(path.read_text(encoding="utf-8"))


def _bullet_dicts(bullets: tuple[Bullet, ...]) -> list[dict]:
    return [{"id": b.id, "text": b.text, "skills": list(b.skills)} for b in bullets]


def _drop_empty(d: dict) -> dict:
    return {k: v for k, v in d.items() if v not in ("", [], ())}


def to_data(master: Master) -> dict:
    """Plain data in file order, optional fields left out when empty."""
    return {
        "experience": [
            _drop_empty({
                "employer": e.employer, "title": e.title, "location": e.location,
                "start": e.start, "end": e.end, "bullets": _bullet_dicts(e.bullets),
            })
            for e in master.experience
        ],
        "projects": [
            _drop_empty({"name": p.name, "start": p.start, "end": p.end, "bullets": _bullet_dicts(p.bullets)})
            for p in master.projects
        ],
        "skills": list(master.skills),
        "education": [
            _drop_empty({
                "school": e.school, "degree": e.degree, "start": e.start, "end": e.end,
                "details": list(e.details),
            })
            for e in master.education
        ],
    }


def dump_master(master: Master, header: str = "") -> str:
    """The master as YAML, with an optional comment header."""
    body = yaml.safe_dump(to_data(master), sort_keys=False, allow_unicode=True, width=100)
    if not header:
        return body
    comment = "\n".join(f"# {line}".rstrip() for line in header.strip().splitlines())
    return f"{comment}\n\n{body}"
