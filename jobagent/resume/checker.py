"""The resume code checker: turns the model's picks into a resume that only says what the
master resume says. Pure functions, no I/O.

Rules (ROADMAP session 3):
- Every bullet must name a real `source_id` from the master. Unknown and repeated ids are
  dropped and counted.
- A rewording is used only if it passes `rewording_ok`; otherwise the master's original
  text is used:
  - every number in it (digits, or number words such as "three") appears in the source bullet;
    so do magnitude words such as "thousands", so a changed date or count is caught;
  - every tool or skill term in it appears in the source bullet or the master vocabulary
    (the skills list plus every bullet's skills); a term is a tech-looking word (GraphQL,
    AWS, k8s, Node.js, C++), a capitalised word mid-sentence (Kafka, Google), or a word from
    a list of common tools (python, docker, terraform);
  - no contact details, and not much longer than the source (light rewordings only).
- Employer, title, location, dates and education are copied from the master by code. The
  reply has no say in them.
- Every experience entry stays (no gaps in the timeline); one with no picked bullet keeps
  its first bullet. Projects appear only when one of their bullets was picked.
- The summary passes the same term check, against everything the master says, and its
  numbers must appear in the master; if it fails, the resume has no summary.
- Skills: the reply's order of the master's skills (master spelling), unknown names
  dropped, then the rest of the master's skills in master order.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from jobagent.profile import has_contact
from jobagent.resume.master import Bullet, Education, Master
from jobagent.resume.tailor import TailorReply

# Common tools and skills that may appear in lower case or at the start of a sentence.
# Words that are also ordinary English (go, rest, express, spring, swift) are left out:
# capitalised mid-sentence they are caught anyway.
TECH_TERMS = frozenset(
    """
    python java javascript typescript golang kotlin scala ruby php perl rust haskell elixir
    matlab sql nosql graphql grpc html css sass scss react angular vue svelte nextjs next.js
    nuxt node.js nodejs django flask fastapi rails laravel .net dotnet docker kubernetes k8s
    helm terraform ansible aws gcp azure s3 ec2 postgres postgresql mysql sqlite mongodb
    redis elasticsearch kafka rabbitmq hadoop airflow dbt snowflake bigquery pandas numpy
    pytorch tensorflow keras scikit sklearn llm llms openai langchain git github gitlab
    jenkins circleci linux unix bash powershell jira figma firebase supabase vercel heroku
    nginx websocket websockets microservices serverless agile scrum kanban tdd selenium
    cypress jest pytest playwright tailwind bootstrap redux webpack vite flutter android ios
    oauth jwt saml tableau excel salesforce shopify wordpress
    """.split()
)

NUMBER_WORDS = {
    w: str(i)
    for i, w in enumerate(
        "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen "
        "fifteen sixteen seventeen eighteen nineteen twenty".split()
    )
}
NUMBER_WORDS.update({"thirty": "30", "forty": "40", "fifty": "50", "hundred": "100", "dozen": "12"})
MAGNITUDES = frozenset({"hundred", "thousand", "million", "billion", "dozen"})

_TOKEN = re.compile(r"\.?[A-Za-z0-9][A-Za-z0-9+#.]*[A-Za-z0-9+#]|[A-Za-z0-9]")
_NUMBER = re.compile(r"\d+(?:[.,]\d+)*")
_WORD = re.compile(r"[a-z]+")
_SENTENCE_START = ".!?:;•-–—("


def _norm(token: str) -> str:
    return token.lower().strip(".")


def _forms(token: str) -> set[str]:
    """A normalised token and its singular/plural forms, so API matches APIs."""
    t = _norm(token)
    forms = {t, t + "s"}
    if len(t) > 3 and t.endswith("s"):
        forms.add(t[:-1])
    return forms


def _allowed(*texts: str) -> set[str]:
    out: set[str] = set()
    for text in texts:
        out.update(_norm(m.group(0)) for m in _TOKEN.finditer(text))
    return out


def _is_term(token: str, sentence_start: bool) -> bool:
    if token.isdigit():
        return False
    if _norm(token) in TECH_TERMS or token.lower() in TECH_TERMS:
        return True
    if any(ch in "+#." for ch in token):
        return True  # Node.js, C++, C#, .NET
    if any(ch.isdigit() for ch in token) and any(ch.isalpha() for ch in token):
        return True  # k8s, S3, EC2
    if any(ch.isupper() for ch in token[1:]):
        return True  # GraphQL, AWS, iOS
    return len(token) > 1 and token[0].isupper() and not sentence_start


def unknown_terms(text: str, allowed_text: str, vocabulary: frozenset[str]) -> list[str]:
    """Tool/skill terms in `text` found neither in `allowed_text` nor in the vocabulary."""
    allowed = _allowed(allowed_text, *vocabulary)
    out = []
    for m in _TOKEN.finditer(text):
        token = m.group(0)
        before = text[: m.start()].rstrip()
        if not _is_term(token, not before or before[-1] in _SENTENCE_START):
            continue
        if not (_forms(token) & allowed):
            out.append(token)
    return out


def numbers(text: str) -> set[str]:
    """Every number in the text, normalised: 1,200 -> 1200, 03 -> 3, "three" -> 3."""
    out = set()
    for m in _NUMBER.finditer(text):
        raw = m.group(0).replace(",", "")
        out.add(str(int(raw)) if raw.isdigit() else raw)
    for word in _WORD.findall(text.lower()):
        if word in NUMBER_WORDS:
            out.add(NUMBER_WORDS[word])
    return out


def _magnitudes(text: str) -> set[str]:
    return {w.rstrip("s") for w in _WORD.findall(text.lower()) if w.rstrip("s") in MAGNITUDES}


def _claims_ok(text: str, source: str, vocabulary: frozenset[str]) -> bool:
    """The shared honesty test: numbers, magnitude words and terms all come from `source`
    (terms may also come from the vocabulary), and no contact details."""
    return (
        numbers(text) <= numbers(source)
        and _magnitudes(text) <= _magnitudes(source)
        and not unknown_terms(text, source, vocabulary)
        and not has_contact(text)
    )


def rewording_ok(rewording: str, source: Bullet, vocabulary: frozenset[str]) -> bool:
    """True if a rewording of `source` makes no claim the master doesn't."""
    limit = max(int(len(source.text) * 1.5), len(source.text) + 40)
    if not rewording.strip() or len(rewording) > limit:
        return False
    return _claims_ok(rewording, source.text, vocabulary)


# --- the whole check -----------------------------------------------------------------


@dataclass(frozen=True)
class CheckedBullet:
    source_id: str
    text: str
    reworded: bool = False


@dataclass(frozen=True)
class TailoredEntry:
    """An experience entry or a project. For projects, title and location are empty."""

    name: str
    title: str
    start: str
    end: str
    location: str
    bullets: tuple[CheckedBullet, ...]


@dataclass(frozen=True)
class CheckReport:
    unknown_ids: int = 0
    duplicate_ids: int = 0
    rewordings_kept: int = 0
    rewordings_rejected: int = 0
    summary_dropped: bool = False
    unknown_skills: int = 0


@dataclass(frozen=True)
class TailoredResume:
    summary: str
    experience: tuple[TailoredEntry, ...]
    projects: tuple[TailoredEntry, ...]
    skills: tuple[str, ...]
    education: tuple[Education, ...]
    report: CheckReport = field(default_factory=CheckReport)


def master_text(master: Master) -> str:
    """Everything the master says, as one text (the summary's allowed source)."""
    parts: list[str] = list(master.skills)
    for e in master.experience:
        parts += [e.employer, e.title, e.location, e.start, e.end]
    for p in master.projects:
        parts += [p.name, p.start, p.end]
    for b in master.bullets.values():
        parts += [b.text, *b.skills]
    for ed in master.education:
        parts += [ed.school, ed.degree, ed.start, ed.end, *ed.details]
    return "\n".join(p for p in parts if p)


def _skills(master: Master, wanted: tuple[str, ...]) -> tuple[tuple[str, ...], int]:
    by_lower = {s.lower(): s for s in master.skills}
    ordered: list[str] = []
    unknown = 0
    for name in wanted:
        skill = by_lower.get(name.lower())
        if skill is None:
            unknown += 1
        elif skill not in ordered:
            ordered.append(skill)
    ordered += [s for s in master.skills if s not in ordered]
    return tuple(ordered), unknown


def check(master: Master, reply: TailorReply) -> TailoredResume:
    """The tailored resume the checked reply allows. Never raises on bad picks."""
    sources = master.bullets
    vocabulary = master.vocabulary
    chosen: dict[str, CheckedBullet] = {}
    unknown = duplicate = kept = rejected = 0
    for pick in reply.picks:
        source = sources.get(pick.source_id)
        if source is None:
            unknown += 1
            continue
        if pick.source_id in chosen:
            duplicate += 1
            continue
        rewording = pick.rewording.strip()
        if not rewording or rewording == source.text:
            chosen[source.id] = CheckedBullet(source.id, source.text)
        elif rewording_ok(rewording, source, vocabulary):
            kept += 1
            chosen[source.id] = CheckedBullet(source.id, rewording, reworded=True)
        else:
            rejected += 1
            chosen[source.id] = CheckedBullet(source.id, source.text)
    order = list(chosen)

    def picked(bullets: tuple[Bullet, ...]) -> tuple[CheckedBullet, ...]:
        ids = {b.id for b in bullets}
        return tuple(chosen[i] for i in order if i in ids)

    experience = []
    for e in master.experience:
        bullets = picked(e.bullets)
        if not bullets and e.bullets:
            bullets = (CheckedBullet(e.bullets[0].id, e.bullets[0].text),)
        experience.append(TailoredEntry(e.employer, e.title, e.start, e.end, e.location, bullets))
    projects = [
        TailoredEntry(p.name, "", p.start, p.end, "", picked(p.bullets))
        for p in master.projects
        if picked(p.bullets)
    ]

    summary = reply.summary.strip()
    summary_dropped = bool(summary) and not _claims_ok(summary, master_text(master), vocabulary)
    skills, unknown_skills = _skills(master, reply.skills)
    return TailoredResume(
        summary="" if summary_dropped else summary,
        experience=tuple(experience),
        projects=tuple(projects),
        skills=skills,
        education=master.education,
        report=CheckReport(
            unknown_ids=unknown,
            duplicate_ids=duplicate,
            rewordings_kept=kept,
            rewordings_rejected=rejected,
            summary_dropped=summary_dropped,
            unknown_skills=unknown_skills,
        ),
    )
