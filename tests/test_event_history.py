"""All reactor events survive restart; only recent ones return to the UI."""
import asyncio
import json
import tempfile
from pathlib import Path

from reactor.config import load_config
from reactor.control.clock import Clock
from reactor.dependencies import StatePaths
from reactor.server.app import create_app
from reactor.supervisor import Supervisor
from tests._support import Checker, request


async def main():
    c = Checker("test_event_history")
    with tempfile.TemporaryDirectory(prefix="event_history_") as directory:
        paths = StatePaths.in_directory(Path(directory))
        current = [1_800_000_000.0]
        clock = Clock(wall=lambda: current[0])
        sup = Supervisor(load_config(), paths=paths, clock=clock)
        sup.report_event("recipe", "pre-start began")
        current[0] += 20
        sup.report_event("command", "operator clicked start")
        sup.report_event("recipe", "deposition began")
        c.check("events before and at run start archive immediately",
                [json.loads(line)["message"] for line in
                 paths.event_history.read_text(encoding="utf-8").splitlines()]
                == ["pre-start began", "operator clicked start",
                    "deposition began"])
        await sup.recording.close()

        replacement = Supervisor(load_config(), paths=paths, clock=clock)
        app = create_app(supervisor=replacement)
        status, payload = await request(app, "/api/events")
        c.check("all events restored after restart",
                status == 200 and [e["message"] for e in payload["events"]]
                == ["pre-start began", "operator clicked start",
                    "deposition began"])
        await replacement.recording.close()

        current[0] += 72 * 3600 - 10
        newer = Supervisor(load_config(), paths=paths, clock=clock)
        c.check("restart only shows preceding 72 hours",
                [e["message"] for e in newer.events]
                == ["operator clicked start", "deposition began"])
        c.check("older events remain permanently archived",
                len(paths.event_history.read_text(encoding="utf-8").splitlines()) == 3)
        newer.report_event("recipe", "later activity")
        c.check("new events continue to append after restoration",
                len(paths.event_history.read_text(encoding="utf-8").splitlines()) == 4)
        await newer.recording.close()
    return c.summary()


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
