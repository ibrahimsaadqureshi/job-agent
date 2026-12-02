"""What the company job-board sources (Greenhouse, Lever, Ashby) share: the companies file
and the fetch loop that asks each company's board in turn.

A board that fails (renamed, removed, network error, odd payload) is logged by its slug and
skipped; only a run where every board fails raises, so the pipeline records a source error.
"""

from __future__ import annotations

import logging
import time
import tomllib
from collections.abc import Callable, Iterable
from pathlib import Path

import requests

from jobagent.models import Job

log = logging.getLogger("jobagent.boards")

COMPANIES_FILE = Path(__file__).with_name("companies.toml")
PAUSE = 0.5  # seconds between boards, to be polite


def load_companies(system: str, path: Path = COMPANIES_FILE) -> dict[str, str]:
    """{board slug: company name} for one system ("greenhouse", "lever", "ashby").

    Entries with a blank name are ignored, so a company can be switched off by blanking it."""
    with path.open("rb") as f:
        table = tomllib.load(f).get(system, {})
    if not isinstance(table, dict):
        raise ValueError(f"companies file: [{system}] must be a table of slug = \"Company name\"")
    return {str(slug): name.strip() for slug, name in table.items() if isinstance(name, str) and name.strip()}


def parse_items(items: Iterable[object], parse_one: Callable[[dict], Job | None]) -> list[Job]:
    """Run parse_one over the dict items, skipping malformed ones and those it rejects."""
    jobs = []
    for item in items:
        if not isinstance(item, dict):
            continue
        try:
            job = parse_one(item)
        except Exception:  # one odd item must not sink the board
            job = None
        if job:
            jobs.append(job)
    return jobs


def fetch_boards(
    session: requests.Session,
    source: str,
    boards: dict[str, str],
    url: Callable[[str], str],
    parse: Callable[[object, str, str], list[Job]],
    pause: float = PAUSE,
) -> list[Job]:
    """Fetch and parse every company's board, pausing between requests."""
    jobs: list[Job] = []
    ok = failed = 0
    for i, (slug, company) in enumerate(boards.items()):
        if i and pause:
            time.sleep(pause)
        try:
            resp = session.get(url(slug))
            resp.raise_for_status()
            got = parse(resp.json(), slug, company)
        except Exception as exc:
            failed += 1
            log.info("%s board %s failed: %s", source, slug, type(exc).__name__)
            continue
        ok += 1
        jobs.extend(got)
    if failed and not ok:
        raise RuntimeError(f"{source}: every board failed")
    if failed:
        log.info("%s: %d boards ok, %d failed", source, ok, failed)
    return jobs
