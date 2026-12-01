import json

import pytest

from fakes import make_job
from jobagent.brief import BriefError, LLMBriefer, build_brief_prompt, parse_brief, render, supported
from jobagent.llm import ProviderChain
from jobagent.llm.base import RateLimited
from jobagent.models import Brief, Requirement

PROFILE = """Software engineer, 2 years of experience.
Built a booking platform in TypeScript and React with Node.js APIs, used by 3,000 travellers.
Automated reporting with Python scripts and Google Sheets.
Projects: Job Agent, a Python pipeline that scores remote jobs with an LLM."""


# --- the evidence checker ------------------------------------------------------------


def test_a_quote_or_close_paraphrase_of_a_profile_line_is_supported():
    assert supported("Built a booking platform in TypeScript and React", PROFILE)
    assert supported("booking platform built with React and TypeScript", PROFILE)
    assert supported("Automated reports using Python scripts and Google Sheets", PROFILE)


def test_claims_the_profile_does_not_make_are_not_supported():
    assert not supported("Led a Kubernetes migration on AWS", PROFILE)
    assert not supported("5 years of TypeScript experience", PROFILE)  # number not in the profile
    assert not supported("used by 30,000 travellers", PROFILE)
    assert not supported("", PROFILE)
    assert not supported("React", PROFILE)  # too short to be evidence
    assert not supported("Built a booking platform in TypeScript", "")


def test_evidence_may_span_two_adjacent_lines_but_not_the_whole_profile():
    profile = "Built a booking platform in TypeScript\nwith React and Node.js APIs\n\nLater: Kubernetes course"
    assert supported("booking platform in TypeScript with React and Node.js", profile)
    assert not supported("booking platform in TypeScript on Kubernetes", "Built a booking platform\nfoo\nbar\nKubernetes")


# --- parsing and validation ----------------------------------------------------------


def reply(**overrides):
    data = {
        "why": "Strong TypeScript and React match.",
        "gap": "No Go experience yet.",
        "requirements": [
            {"requirement": "TypeScript and React", "status": "met", "evidence": "Built a booking platform in TypeScript and React"},
            {"requirement": "Python automation", "status": "partly", "evidence": "Automated reporting with Python scripts"},
            {"requirement": "Go services", "status": "not_yet", "evidence": ""},
        ],
        "highlight": "Job Agent, a Python pipeline that scores remote jobs",
    }
    data.update(overrides)
    return json.dumps(data)


def test_parses_a_valid_brief():
    brief = parse_brief(reply(), PROFILE)
    assert brief.why.startswith("Strong TypeScript")
    assert [r.status for r in brief.requirements] == ["met", "partly", "not_yet"]
    assert brief.requirements[0].evidence.startswith("Built a booking")
    assert brief.highlight.startswith("Job Agent")


def test_unsupported_evidence_downgrades_to_not_yet_and_drops_the_claim():
    brief = parse_brief(
        reply(requirements=[{"requirement": "Kubernetes", "status": "met", "evidence": "Ran Kubernetes clusters at scale"}]),
        PROFILE,
    )
    assert brief.requirements == (Requirement("Kubernetes", "not_yet", ""),)


def test_not_yet_never_carries_evidence_and_status_spellings_are_normalised():
    brief = parse_brief(
        reply(requirements=[
            {"requirement": "Go", "status": "Not yet", "evidence": "Built a booking platform in TypeScript and React"},
            {"requirement": "React", "status": "MET", "evidence": "Built a booking platform in TypeScript and React"},
            {"requirement": "Rust", "status": "maybe", "evidence": "x"},
        ]),
        PROFILE,
    )
    assert [(r.text, r.status, bool(r.evidence)) for r in brief.requirements] == [
        ("Go", "not_yet", False),
        ("React", "met", True),
        ("Rust", "not_yet", False),
    ]


def test_an_invented_highlight_is_dropped():
    assert parse_brief(reply(highlight="A Kubernetes operator for Fortune 500 banks"), PROFILE).highlight == ""


def test_keeps_at_most_six_requirements_and_skips_bad_items():
    items = [{"requirement": f"Skill {i}", "status": "not_yet", "evidence": ""} for i in range(8)]
    items[1:1] = ["junk", {"status": "met"}, {"requirement": "  ", "status": "met"}]
    brief = parse_brief(reply(requirements=items), PROFILE)
    assert [r.text for r in brief.requirements] == [f"Skill {i}" for i in range(6)]


def test_fences_and_prose_are_tolerated():
    assert parse_brief("Here you go:\n```json\n" + reply() + "\n```", PROFILE) is not None


@pytest.mark.parametrize(
    "text",
    ["", "not json", "[1, 2]", reply(why=""), reply(requirements=[]), reply(requirements="none"), reply(why=5)],
)
def test_unusable_replies_give_none(text):
    assert parse_brief(text, PROFILE) is None


def test_long_fields_are_trimmed():
    brief = parse_brief(reply(why="word " * 200, gap="gap " * 200), PROFILE)
    assert len(brief.why) <= 300 and len(brief.gap) <= 200


# --- rendering -----------------------------------------------------------------------


def test_render_marks_each_requirement_and_escapes_every_field():
    brief = Brief(
        why="Fits <b>",
        gap="No Go",
        requirements=(Requirement("A & B", "met", "did A"), Requirement("C", "partly", "some C"), Requirement("D", "not_yet")),
        highlight="Job Agent",
    )
    text = render(brief, esc=lambda s: s.replace("&", "&amp;").replace("<", "&lt;"))
    assert "Fits &lt;b>" in text
    assert "✅ A &amp; B: did A" in text
    assert "◐ C: some C" in text
    assert "✗ D" in text and "✗ D:" not in text
    assert "Job Agent" in text and "No Go" in text


def test_render_leaves_out_empty_gap_and_highlight():
    text = render(Brief(why="Fits", gap="", requirements=(Requirement("A", "met", "did A"),)))
    assert "gap" not in text.lower() and "highlight" not in text.lower()


# --- the LLM briefer -----------------------------------------------------------------


class Replying:
    def __init__(self, *replies, name="p", error=None):
        self.name = name
        self.replies = list(replies)
        self.error = error
        self.prompts = []

    def generate(self, prompt, *, schema=None, max_tokens=2048, temperature=0.2):
        self.prompts.append(prompt)
        if self.error:
            raise self.error
        return self.replies.pop(0) if self.replies else ""


def test_prompt_fills_every_placeholder():
    template = "{profile}|{title}|{company}|{location}|{description}|{reason}"
    out = build_brief_prompt(template, make_job(1, description="d " * 3000), PROFILE, "good", 100)
    assert "{" not in out and "Software Engineer 1" in out and len(out) < len(PROFILE) + 300


def test_briefer_retries_bad_output_once_then_falls_back():
    bad = Replying("nope", "still nope", name="a")
    good = Replying(reply(), name="b")
    brief = LLMBriefer(ProviderChain([bad, good]), template="{profile} {title}").brief(make_job(1), PROFILE, "r")
    assert len(bad.prompts) == 2 and len(good.prompts) == 1
    assert brief.requirements[0].status == "met"


def test_briefer_raises_when_no_provider_gives_a_brief():
    chain = ProviderChain([Replying(error=RateLimited("p: HTTP 429"))])
    with pytest.raises(BriefError):
        LLMBriefer(chain, template="{profile}").brief(make_job(1), PROFILE, "r")
