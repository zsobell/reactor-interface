"""Published frames are stable and slow viewers do not block control."""
import asyncio
import json
import math
import sys
from types import SimpleNamespace

from reactor.testing.virtual_reactor import VirtualReactor
from tests._support import Checker


async def main():
    c = Checker("test_telemetry")
    async with VirtualReactor() as vr:
        sup = vr.sup
        q = sup.subscribe()
        sup.snapshot["pressure"] = 1
        sup.prestart["phase"] = "before"
        await sup._publish()
        frame = q.get_nowait()
        sup.snapshot["pressure"] = 2
        sup.prestart["phase"] = "after"
        c.check("snapshot is frozen per frame", frame["snapshot"]["pressure"] == 1)
        c.check("controller progress is frozen per frame", frame["prestart"]["phase"] == "before")
        for n in range(10):
            sup.snapshot["pressure"] = n
            await asyncio.wait_for(sup._publish(), 0.1)
        c.check("slow viewers have a bounded queue", q.qsize() == 4)
        pressures = [q.get_nowait()["snapshot"]["pressure"] for _ in range(4)]
        c.check("only the newest frames survive", pressures == [6, 7, 8, 9])
        sup.unsubscribe(q)
        await sup._publish()
        c.check("unsubscribed viewers receive no frames", q.empty())

        # The FS-1 can report an infinite fit residual. Python's JSON writer
        # emits Infinity, which every browser rejects before rendering a frame.
        sup.ellipsometer = SimpleNamespace(status=lambda: {"last_fit_diff": math.inf})
        sup.snapshot["pressure"] = math.nan
        sup.prestart["receipts"] = [{"reading": -math.inf}]
        clean = sup.state()
        c.check("FS-1 infinity becomes null", clean["ellipsometer"]["last_fit_diff"] is None)
        c.check("nested non-finite readings become null",
                clean["snapshot"]["pressure"] is None
                and clean["prestart"]["receipts"][0]["reading"] is None)
        c.check("published state is strict browser JSON",
                bool(json.dumps(clean, allow_nan=False)))
        c.check("source readings remain untouched", math.isnan(sup.snapshot["pressure"]))
        sup.ellipsometer = None
    return c.summary()


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
