"""Append-only reactor event archive and 72-hour startup scrollback."""
from __future__ import annotations

import json
import logging
import math
from pathlib import Path

log = logging.getLogger("reactor.event_history")
VISIBLE_SECONDS = 72 * 60 * 60


def append(path: Path, entry: dict) -> None:
    """Save an event immediately, including events outside a run."""
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(entry, ensure_ascii=False) + "\n")
    except OSError as exc:
        log.error("could not append event archive %s: %s", path, exc)


def recent(path: Path, *, now: float) -> list[dict]:
    """Load only the last 72 hours into memory; never alter the archive."""
    rows: list[dict] = []
    try:
        with path.open("r", encoding="utf-8") as stream:
            for line in stream:
                try:
                    entry = json.loads(line)
                    stamp = entry.get("t")
                    if (isinstance(stamp, (int, float)) and math.isfinite(stamp)
                            and now - VISIBLE_SECONDS <= stamp <= now
                            and isinstance(entry.get("kind"), str)
                            and isinstance(entry.get("message"), str)):
                        rows.append(entry)
                except (ValueError, TypeError, AttributeError):
                    continue  # A torn last line must not hide earlier records.
    except FileNotFoundError:
        pass
    except OSError as exc:
        log.error("could not read event archive %s: %s", path, exc)
    return list(rows)
