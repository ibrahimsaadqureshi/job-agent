"""The tailoring prompt and its JSON reply.

The model sees the master resume as numbered bullets and the job text (untrusted, in a
quoted block), and returns one JSON object (TAILOR_SCHEMA):

    {"summary": "1-2 lines", "bullets": [{"source_id": "nw-api", "rewording": ""}, ...],
     "skills": ["Go", ...]}

`parse_tailor` only checks the shape. What may actually appear on the resume is decided by
checker.check, which never trusts the model with employers, titles, dates or education:
any such keys in the reply are ignored here.
"""

from __future__ import annotations

from dataclasses import dataclass

from jobagent.models import Job
from jobagent.resume.master import Bullet, Master
from jobagent.scorer import decode_object, fill, truncate

SUMMARY_MAX = 300
REWORDING_MAX = 400
MAX_PICKS = 30

TAILOR_SCHEMA: dict = {
    "type": "object",
    "properties": {
        "summary": {"type": "string"},
        "bullets": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {"source_id": {"type": "string"}, "rewording": {"type": "string"}},
                "required": ["source_id", "rewording"],
            },
        },
        "skills": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["summary", "bullets", "skills"],
}


@dataclass(frozen=True)
class Pick:
    source_id: str
    rewording: str = ""


@dataclass(frozen=True)
class TailorReply:
    summary: str
    picks: tuple[Pick, ...]
    skills: tuple[str, ...] = ()


def parse_tailor(text: str) -> TailorReply | None:
    """The reply's shape, or None if it is unusable (no JSON object, no bullet picks)."""
    data = decode_object(text)
    if data is None or not isinstance(data.get("bullets"), list):
        return None
    picks = []
    for item in data["bullets"][:MAX_PICKS]:
        if not isinstance(item, dict) or not isinstance(item.get("source_id"), str):
            continue
        rewording = item.get("rewording")
        picks.append(
            Pick(
                source_id=item["source_id"].strip(),
                rewording=truncate(rewording, REWORDING_MAX) if isinstance(rewording, str) else "",
            )
        )
    if not picks:
        return None
    summary = data.get("summary")
    skills = data.get("skills")
    return TailorReply(
        summary=truncate(summary, SUMMARY_MAX) if isinstance(summary, str) else "",
        picks=tuple(picks),
        skills=tuple(s.strip() for s in skills if isinstance(s, str) and s.strip()) if isinstance(skills, list) else (),
    )


def _bullet_line(b: Bullet) -> str:
    skills = f" (skills: {', '.join(b.skills)})" if b.skills else ""
    return f"- {b.id}: {b.text}{skills}"


def master_for_prompt(master: Master) -> str:
    """The master as plain lines: headings for context, then each bullet with its id."""
    lines = []
    for e in master.experience:
        lines.append(f"[{e.title} at {e.employer}]")
        lines.extend(_bullet_line(b) for b in e.bullets)
    for p in master.projects:
        lines.append(f"[Project: {p.name}]")
        lines.extend(_bullet_line(b) for b in p.bullets)
    lines.append(f"SKILLS: {', '.join(master.skills)}")
    return "\n".join(lines)


def build_tailor_prompt(template: str, master: Master, job: Job, description_chars: int) -> str:
    return fill(
        template,
        master=master_for_prompt(master),
        title=job.title,
        company=job.company,
        location=job.location or "not stated",
        description=truncate(job.description, description_chars),
    )
