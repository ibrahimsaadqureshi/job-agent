"""The resume code checker: turns the model's picks into a resume that only says what the
master resume says. Pure functions, no I/O.

Rules (ROADMAP session 3):
- Every bullet must name a real `source_id` from the master. Unknown and repeated ids are
  dropped and counted.
- A rewording is used only if it passes `rewording_ok`; otherwise the master's original
  text is used:
  - every number in it (digits, or number words such as "three" or "sixty") appears in the
    source bullet; so do quantity words such as "thousands", "half", "doubled", "twice" or
    "third", so a changed date, count or ratio is caught;
  - every word in it comes from the source bullet or the master vocabulary (the skills list
    plus every bullet's skills), or is a common English or resume word (and, built, led,
    designed). So an invented tool or skill is rejected however it is written: GraphQL, k8s,
    spark, machine learning, or a capitalised word at the start of a sentence;
  - no contact details, and not much longer than the source (light rewordings only).
- Employer, title, location, dates and education are copied from the master by code. The
  reply has no say in them.
- Every experience entry stays (no gaps in the timeline); one with no picked bullet keeps
  its first bullet. Projects appear only when one of their bullets was picked.
- The summary passes the same word check, against everything the master says, and its
  numbers must appear in the master; if it fails, the resume has no summary.
- Skills: the reply's order of the master's skills (master spelling), unknown names
  dropped, then the rest of the master's skills in master order.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from jobagent.brief import STOPWORDS
from jobagent.profile import has_contact
from jobagent.resume.master import Bullet, Education, Master
from jobagent.resume.tailor import TailorReply

# Words a light rewording may use without the source: function words and common resume
# verbs. Nothing here may also name a tool or skill (go, rest, spark, swift, react are out).
COMMON_WORDS = STOPWORDS | frozenset(
    """
    about across after against along alongside among around before between both during each
    every more most other out through toward towards under up well what when where which
    while who within without including key end new experience year years
    achieve achieved add added analyse analysed analyze analyzed architect architected
    automate automated build built collaborate collaborated contribute contributed create
    created cut debug debugged define defined deliver delivered deploy deployed design
    designed develop developed document documented drive drove enable enabled engineer
    engineered establish established fix fixed grew grow handle handled help helped implement
    implemented improve improved increase increased integrate integrated introduce introduced
    keep kept launch launched lead led maintain maintained make made manage managed mentor
    mentored migrate migrated monitor monitored optimise optimised optimize optimized own
    owned partner partnered plan planned produce produced provide provided rebuild rebuilt
    reduce reduced refactor refactored resolve resolved rewrite rewrote run ran scale scaled
    serve served set ship shipped simplify simplified streamline streamlined support
    supported test tested work worked write wrote
    """.split()
)

NUMBER_WORDS = {
    w: str(i)
    for i, w in enumerate(
        "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen "
        "fifteen sixteen seventeen eighteen nineteen twenty".split()
    )
}
NUMBER_WORDS.update(
    {w: str(10 * i) for i, w in enumerate("thirty forty fifty sixty seventy eighty ninety".split(), 3)}
)
NUMBER_WORDS.update({"hundred": "100", "dozen": "12"})
# Quantity words, by the stem that marks them ("doubled" -> doubl). A rewording may use one
# only if its source does, in any form.
QUANTITY_STEMS = {s: s for s in """
    hundred thousand million billion trillion dozen half doubl tripl quadrupl twice thrice
    quarter first second third fourth fifth sixth seventh eighth ninth tenth
    """.split()} | {"halv": "half"}

_TOKEN = re.compile(r"\.?[A-Za-z0-9][A-Za-z0-9+#.]*[A-Za-z0-9+#]|[A-Za-z0-9]")
_NUMBER = re.compile(r"\d+(?:[.,]\d+)*")
_WORD = re.compile(r"[a-z]+")


def _stem(token: str) -> str:
    """A crude stem, so API matches APIs and build matches building. Applied to both sides."""
    t = token.lower().strip(".")
    if not t.isalpha():
        return t
    for suffix in ("ing", "ed", "es", "s"):
        if t.endswith(suffix) and not t.endswith("ss") and len(t) - len(suffix) >= 3:
            t = t[: -len(suffix)]
            break
    return t[:-1] if len(t) > 3 and t.endswith("e") else t


def _stems(*texts: str) -> set[str]:
    return {_stem(m.group(0)) for text in texts for m in _TOKEN.finditer(text)}


_COMMON = frozenset(_stem(w) for w in COMMON_WORDS)


def unknown_terms(text: str, allowed_text: str, vocabulary: frozenset[str]) -> list[str]:
    """Words in `text` found neither in `allowed_text`, the vocabulary nor the common words.
    Plain numbers and number words are left to the number check."""
    allowed = _stems(allowed_text, *vocabulary) | _COMMON
    out = []
    for m in _TOKEN.finditer(text):
        token = m.group(0)
        if token.isdigit() or token.lower() in NUMBER_WORDS:
            continue
        if _stem(token) not in allowed:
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


def _quantities(text: str) -> set[str]:
    out = set()
    for word in _WORD.findall(text.lower()):
        if word.endswith("fold"):
            out.add(word)  # twofold, tenfold
        out.update(key for stem, key in QUANTITY_STEMS.items() if word.startswith(stem))
    return out


def _claims_ok(text: str, source: str, vocabulary: frozenset[str]) -> bool:
    """The shared honesty test: numbers, quantity words and words all come from `source`
    (words may also come from the vocabulary or the common words), and no contact details."""
    return (
        numbers(text) <= numbers(source)
        and _quantities(text) <= _quantities(source)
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
