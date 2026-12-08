"""The dose Baratron updates independently of thermocouples and run rows."""
import asyncio

from reactor.testing.virtual_reactor import VirtualReactor
from reactor.devices.nidaq import AiSpec, NiDaqBackend
from tests._support import Checker


async def main():
    c = Checker("test_gauge_poll")
    class Task:
        def __init__(self, value):
            self.value = value
            self.calls = 0

        def read(self):
            self.calls += 1
            return self.value

    backend = NiDaqBackend()
    fast_task, slow_task = Task(0.02), Task(25.0)
    backend._ai_tasks = {
        "cDAQ2Mod1:voltage": (fast_task, [AiSpec("gauge.prec1_dose", "cDAQ2Mod1/ai1")]),
        "cDAQ1Mod4:thermocouple": (slow_task, [AiSpec("stage.temp", "cDAQ1Mod4/ai1")]),
    }
    readings = backend._read_ai_sync({"cDAQ2Mod1"})
    c.check("driver reads only selected module",
            [r.key for r in readings] == ["gauge.prec1_dose"]
            and fast_task.calls == 1 and slow_task.calls == 0)
    async with VirtualReactor() as vr:
        sup = vr.sup
        gauge = "gauge.prec1_dose"
        vr.daq.raw[gauge] = 0.02
        await sup._cycle()
        c.check("slow poll does not sample dose Baratron", gauge not in sup.snapshot_seq)
        await sup._gauge_cycle()
        c.check("fast poll samples dose Baratron", sup.snapshot[gauge] == 0.02)
        first_seq = sup.snapshot_seq[gauge]
        vr.daq.raw[gauge] = 0.03
        await sup._cycle()
        c.check("slow poll leaves dose reading alone",
                sup.snapshot[gauge] == 0.02 and sup.snapshot_seq[gauge] == first_seq)
        await sup._gauge_cycle()
        c.check("next fast poll updates dose reading",
                sup.snapshot[gauge] == 0.03 and sup.snapshot_seq[gauge] > first_seq)
        c.check("recording row rate remains configured at five hertz",
                sup.cfg.site.current_hz == 5.0 and sup.cfg.site.gauge_hz == 10.0)
    return c.summary()


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
