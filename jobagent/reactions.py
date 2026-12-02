"""Emoji reactions on a job's Slack message -> its Sheet status (pure rules, no I/O).

✅ applied · 👎 skipped · 🎤 interviewing · ❌ rejected · 🎉 offer, plus two requests that are
only recorded for now: 📄 resume (session 3) and 📨 email draft (session 6).

The Sheet's `reactions_seen` column holds the set recorded at the last sync, as sorted words
("applied,resume"), so a sync only acts on what changed since then:
- Same set as last time: nothing changes, so a status the owner edited by hand stays.
- Different set: `reactions_seen` is rewritten. `status` changes only when the stage the
  reactions point to (the furthest one: offer > interviewing > applied > rejected > skipped)
  differs from the stage they pointed to last time. Adding 📄, or a lower-stage emoji, never
  undoes a hand edit, and removing every status emoji keeps the current status.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable

# Furthest stage last.
STAGES: tuple[str, ...] = ("skipped", "rejected", "applied", "interviewing", "offer")
REQUESTS: tuple[str, ...] = ("resume", "email")

# Slack reaction name -> the word recorded in `reactions_seen`.
EMOJI: dict[str, str] = {
    "white_check_mark": "applied",  # ✅
    "heavy_check_mark": "applied",  # ✔️
    "-1": "skipped",  # 👎
    "thumbsdown": "skipped",
    "microphone": "interviewing",  # 🎤
    "x": "rejected",  # ❌
    "tada": "offer",  # 🎉
    "page_facing_up": "resume",  # 📄
    "incoming_envelope": "email",  # 📨
}
KNOWN = frozenset(EMOJI.values())


@dataclass(frozen=True)
class Change:
    """What to write for one row. `status` may equal the current one (only the set moved)."""

    status: str
    reactions_seen: str


def words(names: Iterable[str]) -> frozenset[str]:
    """The known words for Slack reaction names; skin tones ("-1::skin-tone-2") count as the base."""
    return frozenset(EMOJI[n.split("::")[0]] for n in names if n.split("::")[0] in EMOJI)


def encode(names: Iterable[str]) -> str:
    """The `reactions_seen` value for these reactions."""
    return ",".join(sorted(words(names)))


def decode(value: str) -> frozenset[str]:
    """The words in a `reactions_seen` cell; anything unknown (a stray hand edit) is ignored."""
    return frozenset(w.strip() for w in str(value or "").split(",")) & KNOWN


def _stage(seen: frozenset[str]) -> str | None:
    found = [s for s in STAGES if s in seen]
    return found[-1] if found else None


def status_for(names: Iterable[str]) -> str | None:
    """The status these reactions point to (furthest stage wins), or None."""
    return _stage(words(names))


def decide(status: str, reactions_seen: str, names: Iterable[str]) -> Change | None:
    """The write for one row, or None when its reactions haven't changed since the last sync."""
    now, before = words(names), decode(reactions_seen)
    if now == before:
        return None
    stage = _stage(now)
    new_status = stage if stage is not None and stage != _stage(before) else status
    return Change(status=new_status, reactions_seen=",".join(sorted(now)))
