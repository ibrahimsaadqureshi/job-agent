"""Ashby job boards: one public job board per company, listed in companies.toml.

API: https://api.ashbyhq.com/posting-api/job-board/{slug}?includeCompensation=true
`workplaceType` ("Remote", "Hybrid", "OnSite") wins over `isRemote`, which is also true for
hybrid jobs. When both are missing the location text decides. The primary location and the
secondary ones are joined, so the filter sees every place the job is open to.
`applyUrl` is the company's application form on Ashby.
"""

from __future__ import annotations

import requests

from jobagent.models import Job
from jobagent.sources._boards import PAUSE, fetch_boards, load_companies, parse_items
from jobagent.sources._util import as_tags, clean, from_iso, remote_location

API = "https://api.ashbyhq.com/posting-api/job-board/{slug}?includeCompensation=true"
_WORKPLACE = {"remote": True, "hybrid": False, "onsite": False}


def board_url(slug: str) -> str:
    return API.format(slug=slug)


def _remote(item: dict) -> bool | None:
    workplace = _WORKPLACE.get(str(item.get("workplaceType") or "").lower())
    if workplace is not None:
        return workplace
    flag = item.get("isRemote")
    return flag if isinstance(flag, bool) else None


def _salary(item: dict) -> str:
    if not item.get("shouldDisplayCompensationOnJobPostings"):
        return ""
    return clean((item.get("compensation") or {}).get("compensationTierSummary"))


def parse_job(item: dict, company: str) -> Job | None:
    title = clean(item.get("title"))
    url = clean(item.get("jobUrl"))
    if not title or not url or item.get("isListed") is False:
        return None
    secondary = [s.get("location") for s in item.get("secondaryLocations") or [] if isinstance(s, dict)]
    places = [p for p in [item.get("location"), *secondary] if isinstance(p, str)]
    location = remote_location(places, _remote(item))
    if location is None:
        return None
    return Job(
        source="ashby",
        url=url,
        title=title,
        company=company,
        location=location,
        description=str(item.get("descriptionPlain") or "").strip(),
        posted_at=from_iso(item.get("publishedAt")),
        salary=_salary(item),
        tags=as_tags([item.get(k) for k in ("department", "team") if isinstance(item.get(k), str)]),
        apply_url=clean(item.get("applyUrl")) or url,
        source_id=clean(item.get("id")),
    )


def parse(payload: object, slug: str, company: str) -> list[Job]:
    """Jobs from one company's board. Unlisted, malformed and on-site-abroad jobs are skipped."""
    items = payload.get("jobs") if isinstance(payload, dict) else None
    if not isinstance(items, list):
        raise ValueError(f"ashby {slug}: response has no jobs list")
    return parse_items(items, lambda item: parse_job(item, company))


class AshbySource:
    name = "ashby"
    label = "Ashby"

    def __init__(self, boards: dict[str, str] | None = None, pause: float = PAUSE):
        self.boards = boards
        self.pause = pause

    def fetch(self, session: requests.Session) -> list[Job]:
        boards = self.boards if self.boards is not None else load_companies(self.name)
        return fetch_boards(session, self.name, boards, board_url, parse, self.pause)
