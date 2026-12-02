"""Greenhouse job boards: one public board per company, listed in companies.toml.

API: https://boards-api.greenhouse.io/v1/boards/{slug}/jobs?content=true
Greenhouse has no structured remote field, so the location text decides: "Remote, ...",
"Home based - ..." and the like are kept, and on-site jobs outside Pakistan are dropped.
`absolute_url` is the company's own posting page with the application form.
"""

from __future__ import annotations

import html

import requests

from jobagent.models import Job
from jobagent.sources._boards import PAUSE, fetch_boards, load_companies, parse_items
from jobagent.sources._util import as_tags, clean, from_iso, html_to_text, remote_location

API = "https://boards-api.greenhouse.io/v1/boards/{slug}/jobs?content=true"


def board_url(slug: str) -> str:
    return API.format(slug=slug)


def parse_job(item: dict, company: str) -> Job | None:
    title = clean(item.get("title"))
    url = clean(item.get("absolute_url"))
    if not title or not url:
        return None
    place = (item.get("location") or {}).get("name") or ""
    location = remote_location([place], None)
    if location is None:
        return None
    departments = [d.get("name") for d in item.get("departments") or [] if isinstance(d, dict)]
    return Job(
        source="greenhouse",
        url=url,
        title=title,
        company=company,
        location=location,
        # Greenhouse escapes the HTML once more; unescape it before stripping the tags.
        description=html_to_text(html.unescape(item.get("content") or "")),
        posted_at=from_iso(item.get("first_published")) or from_iso(item.get("updated_at")),
        tags=as_tags([d for d in departments if isinstance(d, str)]),
        apply_url=url,
        source_id=clean(item.get("id")),
    )


def parse(payload: object, slug: str, company: str) -> list[Job]:
    """Jobs from one company's board. Malformed items and on-site jobs abroad are skipped."""
    items = payload.get("jobs") if isinstance(payload, dict) else None
    if not isinstance(items, list):
        raise ValueError(f"greenhouse {slug}: response has no jobs list")
    return parse_items(items, lambda item: parse_job(item, company))


class GreenhouseSource:
    name = "greenhouse"
    label = "Greenhouse"

    def __init__(self, boards: dict[str, str] | None = None, pause: float = PAUSE):
        self.boards = boards
        self.pause = pause

    def fetch(self, session: requests.Session) -> list[Job]:
        boards = self.boards if self.boards is not None else load_companies(self.name)
        return fetch_boards(session, self.name, boards, board_url, parse, self.pause)
