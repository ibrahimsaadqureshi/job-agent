"""Lever job boards: one public postings list per company, listed in companies.toml.

API: https://api.lever.co/v0/postings/{slug}?mode=json
`workplaceType` is "remote", "hybrid", "onsite" or "unspecified"; for "unspecified" the
location text decides. `applyUrl` is the company's application form on Lever.
"""

from __future__ import annotations

import requests

from jobagent.models import Job
from jobagent.sources._boards import PAUSE, fetch_boards, load_companies, parse_items
from jobagent.sources._util import as_tags, clean, format_salary, from_epoch, html_to_text, remote_location

API = "https://api.lever.co/v0/postings/{slug}?mode=json"
_WORKPLACE = {"remote": True, "hybrid": False, "onsite": False, "on-site": False}


def board_url(slug: str) -> str:
    return API.format(slug=slug)


def _description(item: dict) -> str:
    parts = [str(item.get("descriptionPlain") or "").strip()]
    for section in item.get("lists") or []:
        if isinstance(section, dict):
            parts.append(clean(section.get("text")))
            parts.append(html_to_text(section.get("content")))
    parts.append(str(item.get("additionalPlain") or "").strip())
    return "\n\n".join(p for p in parts if p)


def _salary(item: dict) -> str:
    pay = item.get("salaryRange")
    if not isinstance(pay, dict):
        return ""
    # interval looks like "per-year-salary" or "per-hour-wage"
    period = str(pay.get("interval") or "").removeprefix("per-").split("-")[0]
    return format_salary(pay.get("min"), pay.get("max"), pay.get("currency"), period)


def parse_job(item: dict, company: str) -> Job | None:
    title = clean(item.get("text"))
    url = clean(item.get("hostedUrl"))
    if not title or not url:
        return None
    categories = item.get("categories") or {}
    places = categories.get("allLocations") or [categories.get("location") or ""]
    remote = _WORKPLACE.get(str(item.get("workplaceType") or "").lower())
    location = remote_location([p for p in places if isinstance(p, str)], remote)
    if location is None:
        return None
    created = item.get("createdAt")
    return Job(
        source="lever",
        url=url,
        title=title,
        company=company,
        location=location,
        description=_description(item),
        posted_at=from_epoch(int(created) // 1000) if isinstance(created, (int, float)) else None,
        salary=_salary(item),
        tags=as_tags([categories.get(k) for k in ("department", "team") if isinstance(categories.get(k), str)]),
        apply_url=clean(item.get("applyUrl")) or url,
        source_id=clean(item.get("id")),
    )


def parse(payload: object, slug: str, company: str) -> list[Job]:
    """Jobs from one company's postings list. Malformed items and on-site jobs abroad are skipped."""
    if not isinstance(payload, list):
        raise ValueError(f"lever {slug}: response is not a postings list")
    return parse_items(payload, lambda item: parse_job(item, company))


class LeverSource:
    name = "lever"
    label = "Lever"

    def __init__(self, boards: dict[str, str] | None = None, pause: float = PAUSE):
        self.boards = boards
        self.pause = pause

    def fetch(self, session: requests.Session) -> list[Job]:
        boards = self.boards if self.boards is not None else load_companies(self.name)
        return fetch_boards(session, self.name, boards, board_url, parse, self.pause)
