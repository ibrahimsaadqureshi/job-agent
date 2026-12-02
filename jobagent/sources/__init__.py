"""Job sources. Each module exposes one class implementing jobagent.interfaces.Source.

Order matters: in-run dedupe keeps the first source that lists a job. The companies' own
job boards (Greenhouse, Lever, Ashby) come first, so a job listed there and on HN or
Himalayas keeps the direct application link. The boards to read are in companies.toml.

Each source module also exposes a pure `parse(payload) -> list[Job]`, so parsers
are tested against saved fixtures with no network.
"""

from __future__ import annotations

from jobagent.interfaces import Source
from jobagent.sources.ashby import AshbySource
from jobagent.sources.greenhouse import GreenhouseSource
from jobagent.sources.himalayas import HimalayasSource
from jobagent.sources.hn import HnSource
from jobagent.sources.lever import LeverSource

ALL_SOURCES: list[Source] = [GreenhouseSource(), LeverSource(), AshbySource(), HnSource(), HimalayasSource()]


def get_sources(names: list[str] | None = None) -> list[Source]:
    """All sources, or only the named ones (in registry order). Unknown names raise."""
    if not names:
        return list(ALL_SOURCES)
    known = {s.name: s for s in ALL_SOURCES}
    unknown = [n for n in names if n not in known]
    if unknown:
        raise ValueError(f"unknown source(s): {', '.join(unknown)}; known: {', '.join(known) or 'none yet'}")
    return [s for s in ALL_SOURCES if s.name in names]
