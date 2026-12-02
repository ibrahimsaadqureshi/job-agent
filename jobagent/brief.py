"""Job briefs: why a top job fits, its main gap, and its key requirements checked against
the profile, for the job's Slack thread.

- One LLM request per top job (BRIEF_TOP_N, default 3), through the same ProviderChain as
  scoring, so the backup model and quota handling are shared.
- The reply must be one JSON object (BRIEF_SCHEMA). It is validated field by field, and
  every "met"/"partly" must carry evidence that quotes or closely follows a profile line
  (`supported`, a code check, not only a prompt rule). Evidence that doesn't check out turns
  the requirement into "not yet" and the claim is dropped. An invented highlight is dropped.
- Job text is untrusted: it only reaches the model inside the prompt's quoted block, and the
  output is escaped by the caller before it is posted anywhere.

Logs carry counts and error types only.
"""

from __future__ import annotations

import logging
import re
from typing import Callable

from jobagent.llm import ProviderChain
from jobagent.llm.base import Provider
from jobagent.models import REQUIREMENT_STATUSES, Brief, Job, Requirement
from jobagent.scorer import decode_object, fill, load_prompt, truncate

log = logging.getLogger("jobagent.brief")

WHY_MAX = 300
GAP_MAX = 200
REQUIREMENT_MAX = 120
EVIDENCE_MAX = 200
HIGHLIGHT_MAX = 200
MAX_REQUIREMENTS = 6
MIN_COVERAGE = 0.6  # share of the evidence's words that must appear in one profile passage
MIN_WORDS = 2

BRIEF_SCHEMA: dict = {
    "type": "object",
    "properties": {
        "why": {"type": "string"},
        "gap": {"type": "string"},
        "requirements": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "requirement": {"type": "string"},
                    "status": {"type": "string", "enum": list(REQUIREMENT_STATUSES)},
                    "evidence": {"type": "string"},
                },
                "required": ["requirement", "status", "evidence"],
            },
        },
        "highlight": {"type": "string"},
    },
    "required": ["why", "gap", "requirements", "highlight"],
}

MARKS = {"met": "✅", "partly": "◐", "not_yet": "✗"}


class BriefError(RuntimeError):
    """No provider produced a usable brief. The job is posted without one."""


# --- The evidence check --------------------------------------------------------------

_WORD = re.compile(r"[a-z0-9][a-z0-9+#.]*")
_STOPWORDS = frozenset(
    "a an and the of in on at to for with by from as or is are was were be been it its this that "
    "these those my our your their i we you he she they me us using use used via into over per "
    "has have had do did can will also all any some such than then so not no".split()
)


def _words(text: str) -> list[str]:
    out = []
    for word in _WORD.findall(text.lower()):
        word = word.rstrip(".")
        if len(word) > 3 and word.endswith("s"):
            word = word[:-1]  # plain plural folding, applied to both sides
        if word:
            out.append(word)
    return out


def supported(evidence: str, profile: str, *, window: int = 2) -> bool:
    """True when the evidence quotes or closely follows the profile.

    Most of its words must appear in one profile line (or up to `window` adjacent lines,
    since PDF text wraps mid-sentence), and every number in it must appear in the profile,
    so "5 years" or "30,000 users" can't be made up.
    """
    content = [w for w in _words(evidence) if w not in _STOPWORDS]
    if len(content) < MIN_WORDS:
        return False
    if any(ch.isdigit() for w in content for ch in w):
        profile_words = set(_words(profile))
        if any(w not in profile_words for w in content if any(ch.isdigit() for ch in w)):
            return False
    lines = [set(_words(line)) for line in profile.splitlines() if line.strip()]
    passages = [set().union(*lines[i : i + n]) for n in range(1, window + 1) for i in range(len(lines) - n + 1)]
    if not passages:
        return False
    best = max(sum(1 for w in content if w in passage) for passage in passages)
    return best / len(content) >= MIN_COVERAGE


# --- Output validation ---------------------------------------------------------------


def _status(value: object) -> str:
    key = re.sub(r"[\s-]+", "_", str(value).strip().lower())
    return key if key in REQUIREMENT_STATUSES else "not_yet"


def _requirement(item: object, profile: str) -> Requirement | None:
    if not isinstance(item, dict):
        return None
    text = item.get("requirement")
    if not isinstance(text, str) or not text.strip():
        return None
    status = _status(item.get("status", ""))
    evidence = item.get("evidence")
    evidence = truncate(evidence, EVIDENCE_MAX) if isinstance(evidence, str) else ""
    if status == "not_yet" or not supported(evidence, profile):
        return Requirement(truncate(text, REQUIREMENT_MAX), "not_yet", "")
    return Requirement(truncate(text, REQUIREMENT_MAX), status, evidence)


def parse_brief(text: str, profile: str) -> Brief | None:
    """A checked Brief from a model reply, or None if the reply is unusable."""
    data = decode_object(text)
    if data is None:
        return None
    why, gap, items, highlight = (data.get(k) for k in ("why", "gap", "requirements", "highlight"))
    if not isinstance(why, str) or not why.strip() or not isinstance(items, list):
        return None
    requirements = tuple(r for r in (_requirement(i, profile) for i in items) if r)[:MAX_REQUIREMENTS]
    if not requirements:
        return None
    highlight = truncate(highlight, HIGHLIGHT_MAX) if isinstance(highlight, str) else ""
    return Brief(
        why=truncate(why, WHY_MAX),
        gap=truncate(gap, GAP_MAX) if isinstance(gap, str) else "",
        requirements=requirements,
        highlight=highlight if supported(highlight, profile) else "",
    )


# --- Rendering -----------------------------------------------------------------------


def render(brief: Brief, esc: Callable[[str], str] = lambda s: s) -> str:
    """The brief as Slack mrkdwn lines. `esc` escapes model text (Slack passes slack.escape)."""
    lines = [f"*Why it fits:* {esc(brief.why)}"]
    if brief.gap:
        lines.append(f"*Main gap:* {esc(brief.gap)}")
    lines.append("*Key requirements:*")
    for r in brief.requirements:
        line = f"{MARKS[r.status]} {esc(r.text)}"
        lines.append(f"{line}: {esc(r.evidence)}" if r.evidence else line)
    if brief.highlight:
        lines.append(f"*Project to highlight:* {esc(brief.highlight)}")
    return "\n".join(lines)


# --- The briefer ---------------------------------------------------------------------


def build_brief_prompt(template: str, job: Job, profile: str, reason: str, description_chars: int) -> str:
    return fill(
        template,
        profile=profile.strip(),
        title=job.title,
        company=job.company,
        location=job.location or "not stated",
        description=truncate(job.description, description_chars),
        reason=reason or "not given",
    )


class LLMBriefer:
    """Implements interfaces.Briefer on top of a ProviderChain."""

    def __init__(self, chain: ProviderChain, *, description_chars: int = 2500, template: str | None = None):
        self.chain = chain
        self.description_chars = description_chars
        self.template = template or load_prompt("brief")

    def brief(self, job: Job, profile: str, reason: str) -> Brief:
        prompt = build_brief_prompt(self.template, job, profile, reason, self.description_chars)

        def task(provider: Provider) -> Brief | None:
            # Unusable output gets one retry on the same provider, then the next provider.
            for _ in range(2):
                parsed = parse_brief(provider.generate(prompt, schema=BRIEF_SCHEMA, max_tokens=900), profile)
                if parsed:
                    return parsed
            return None

        brief = self.chain.run(task)
        if brief is None:
            raise BriefError("no provider produced a usable brief")
        return brief
