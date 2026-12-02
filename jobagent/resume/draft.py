"""`python -m jobagent resume init`: a first draft of the master resume from the resume PDF.

- The PDF text is contact-stripped (profile.strip_contacts) before it reaches the LLM, so
  the draft never holds the name, email, phone or links.
- One LLM request through the usual ProviderChain; the reply must be one JSON object
  (DRAFT_SCHEMA). Unusable output gets one retry, then the next provider.
- Code checks, not only prompt rules: a bullet is kept only if it closely follows the PDF
  text (brief.supported, every number included); a skill only if the PDF names it; a
  bullet's skill tag only if its bullet or the skills list names it. Dropped items are
  counted so the owner can add them back by hand.
- Bullet ids are made by code (employer or project name + a number), never by the model.
- The result passes master.parse_master before anything is written. The file is written
  outside the repo with owner-only permissions and is never overwritten without --force.

Logs and printed output are counts only.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path

from jobagent.brief import supported
from jobagent.llm import ProviderChain
from jobagent.llm.base import Provider
from jobagent.profile import has_contact
from jobagent.resume.master import Master, MasterError, dump_master, parse_master
from jobagent.scorer import decode_object, fill, load_prompt

MAX_TOKENS = 8192
SUPPORT_WINDOW = 4  # a bullet may wrap over up to 4 lines of PDF text

_BULLETS = {
    "type": "array",
    "items": {
        "type": "object",
        "properties": {"text": {"type": "string"}, "skills": {"type": "array", "items": {"type": "string"}}},
        "required": ["text", "skills"],
    },
}
DRAFT_SCHEMA: dict = {
    "type": "object",
    "properties": {
        "experience": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "employer": {"type": "string"},
                    "title": {"type": "string"},
                    "location": {"type": "string"},
                    "start": {"type": "string"},
                    "end": {"type": "string"},
                    "bullets": _BULLETS,
                },
                "required": ["employer", "title", "start", "end", "bullets"],
            },
        },
        "projects": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "name": {"type": "string"},
                    "start": {"type": "string"},
                    "end": {"type": "string"},
                    "bullets": _BULLETS,
                },
                "required": ["name", "bullets"],
            },
        },
        "skills": {"type": "array", "items": {"type": "string"}},
        "education": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "school": {"type": "string"},
                    "degree": {"type": "string"},
                    "start": {"type": "string"},
                    "end": {"type": "string"},
                    "details": {"type": "array", "items": {"type": "string"}},
                },
                "required": ["school", "degree"],
            },
        },
    },
    "required": ["experience", "projects", "skills", "education"],
}

HEADER = """\
Master resume: every claim a tailored resume may make. Drafted by `python -m jobagent resume init`.
Review it: fix anything wrong, add what is missing, delete what you don't want to claim.
Each bullet has an id (keep ids unique) and the skills it shows. No contact details here:
they go on one line in RESUME_CONTACT in ~/.config/job-agent/.env."""


class DraftError(RuntimeError):
    """No provider produced a usable draft. The message is safe to show."""


@dataclass(frozen=True)
class DraftReport:
    bullets_dropped: int = 0  # not found in the PDF text
    skills_dropped: int = 0  # skills or skill tags the PDF / bullet doesn't name


def _str(value: object) -> str:
    return re.sub(r"\s+", " ", value).strip() if isinstance(value, str) else ""


def _list(value: object) -> list:
    return value if isinstance(value, list) else []


def _slug(name: str) -> str:
    words = re.findall(r"[a-z0-9]+", name.lower())
    return "-".join(words[:2])[:20].strip("-") or "item"


def _names(text: str, term: str) -> bool:
    """True if `text` names `term` as a whole word, ignoring case."""
    return re.search(rf"(?<![\w]){re.escape(term)}(?![\w])", text, re.IGNORECASE) is not None


class _Builder:
    """Cleans the model's reply against the resume text and numbers the bullets."""

    def __init__(self, resume_text: str):
        self.resume_text = resume_text
        self.used_ids: set[str] = set()
        self.bullets_dropped = 0
        self.skills_dropped = 0
        self.skills: list[str] = []

    def skill_list(self, value: object) -> list[str]:
        out: list[str] = []
        for raw in _list(value):
            skill = _str(raw)
            if not skill or skill.lower() in (s.lower() for s in out):
                continue
            if _names(self.resume_text, skill) and not has_contact(skill):
                out.append(skill)
            else:
                self.skills_dropped += 1
        self.skills = out
        return out

    def _new_id(self, prefix: str) -> str:
        n = 1
        while f"{prefix}-{n}" in self.used_ids:
            n += 1
        self.used_ids.add(f"{prefix}-{n}")
        return f"{prefix}-{n}"

    def bullets(self, value: object, owner: str) -> list[dict]:
        out = []
        prefix = _slug(owner)
        for item in _list(value):
            if not isinstance(item, dict):
                continue
            text = _str(item.get("text"))
            if not text or has_contact(text) or not supported(text, self.resume_text, window=SUPPORT_WINDOW):
                self.bullets_dropped += 1
                continue
            tags: list[str] = []
            for raw in _list(item.get("skills")):
                tag = _str(raw)
                if not tag or tag in tags:
                    continue
                if _names(text, tag) or tag.lower() in (s.lower() for s in self.skills):
                    tags.append(tag)
                else:
                    self.skills_dropped += 1
            out.append({"id": self._new_id(prefix), "text": text, "skills": tags})
        return out


def build_draft_data(reply: dict, resume_text: str) -> tuple[dict, DraftReport]:
    """The model's reply as master-resume data, with unsupported items dropped."""
    b = _Builder(resume_text)
    skills = b.skill_list(reply.get("skills"))
    experience = []
    for item in _list(reply.get("experience")):
        if not isinstance(item, dict):
            continue
        employer = _str(item.get("employer"))
        entry = {
            "employer": employer,
            "title": _str(item.get("title")),
            "location": _str(item.get("location")),
            "start": _str(item.get("start")),
            "end": _str(item.get("end")),
            "bullets": b.bullets(item.get("bullets"), employer),
        }
        experience.append({k: v for k, v in entry.items() if v or k in ("employer", "title", "start", "bullets")})
    projects = []
    for item in _list(reply.get("projects")):
        if not isinstance(item, dict):
            continue
        name = _str(item.get("name"))
        entry = {"name": name, "start": _str(item.get("start")), "end": _str(item.get("end")),
                 "bullets": b.bullets(item.get("bullets"), name)}
        projects.append({k: v for k, v in entry.items() if v or k in ("name", "bullets")})
    education = []
    for item in _list(reply.get("education")):
        if not isinstance(item, dict):
            continue
        entry = {
            "school": _str(item.get("school")),
            "degree": _str(item.get("degree")),
            "start": _str(item.get("start")),
            "end": _str(item.get("end")),
            "details": [d for d in (_str(x) for x in _list(item.get("details"))) if d and not has_contact(d)],
        }
        education.append({k: v for k, v in entry.items() if v or k in ("school", "degree")})
    data = {"experience": experience, "projects": projects, "skills": skills, "education": education}
    return data, DraftReport(bullets_dropped=b.bullets_dropped, skills_dropped=b.skills_dropped)


def parse_draft(text: str, resume_text: str) -> tuple[Master, DraftReport] | None:
    """A validated Master from a model reply, or None if the reply is unusable."""
    reply = decode_object(text)
    if reply is None:
        return None
    data, report = build_draft_data(reply, resume_text)
    try:
        return parse_master(data), report
    except MasterError:
        return None


def draft_master(chain: ProviderChain, resume_text: str, *, template: str | None = None) -> tuple[Master, DraftReport]:
    prompt = fill(template or load_prompt("resume_init"), resume=resume_text.strip())

    def task(provider: Provider) -> tuple[Master, DraftReport] | None:
        for _ in range(2):
            parsed = parse_draft(provider.generate(prompt, schema=DRAFT_SCHEMA, max_tokens=MAX_TOKENS), resume_text)
            if parsed:
                return parsed
        return None

    result = chain.run(task)
    if result is None:
        raise DraftError("no provider produced a usable master resume draft")
    return result


def write_master(path: Path, master: Master, *, force: bool = False) -> None:
    """Write the master YAML with owner-only permissions. Never overwrites without force."""
    if path.exists() and not force:
        raise FileExistsError(str(path))
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(dump_master(master, HEADER))
    os.replace(tmp, path)
