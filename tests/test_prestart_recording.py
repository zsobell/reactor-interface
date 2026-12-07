"""A pre-start leaves a dated, named trace through run handoff or abort."""
import asyncio
import json
from pathlib import Path

from reactor.devices.ellipsometer import EllipsometerPoint
from reactor.testing.virtual_reactor import VirtualReactor
from tests._support import Checker, autotick, wait_for


def rows(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


async def main() -> int:
    c = Checker("test_prestart_recording")

    async with VirtualReactor() as vr:
        vr.instruments["ammeter"].value = 0.001
        vr.daq.raw["pressure"] = 0.01
        vr.supplies["hv"].hv_on = True
        tick = await autotick(vr, period=0.02)
        try:
            await vr.sup.start_prestart(dict(run_name="MoExp1", valve_delay_s=0,
                                            hold_s=0.01))
            opened = vr.sup.logger.prestart_path
            c.check("file opens in named data folder", opened is not None
                    and opened.parent.name == "MoExp1" and opened.exists())
            c.check("pre-start reaches primed state",
                    await wait_for(lambda: vr.sup.prestart.get("primed")))
            await vr.tick()
            vr.sup._on_ellipsometer_point(EllipsometerPoint(
                index=1, time_s=2.5, thickness=11.2, thickness_unit="nm",
                fit_diff=0.02, intensity=20.0, temp=22.0,
                align_x=0.0, align_y=0.0, t_recv=vr.sup.clock.wall(),
                raw={"Thick(nm)": 11.2}))
            await vr.sup.recording.drain()
            before_run = rows(opened)
            samples = [row for row in before_run if row["type"] == "sample"]
            c.check("primed interval remains recorded", vr.sup.logger.status()["prestart"]["active"]
                    and any(row["prestart"]["primed"] for row in samples))
            c.check("pressure and current are saved with dates", any(
                row["channels"].get("pressure") is not None
                and row["channels"].get("inst_ammeter") is not None
                and "T" in row["iso_time"] for row in samples))
            c.check("pre-start events are saved", any(
                row["type"] == "event" and "pre-start sequence started" in row["message"]
                for row in before_run))
            c.check("film measurement is saved", any(
                row["type"] == "ellipsometer" and row["thickness_live"] == 11.2
                for row in before_run))
            await vr.sup.start_ald_run(dict(run_name="MoExp1", cycles=1))
            await vr.sup.recording.drain()
            final = rows(opened)
            c.check("run handoff closes trace next to run data",
                    not vr.sup.logger.status()["prestart"]["active"]
                    and opened.parent == vr.sup.logger.run_path.parent
                    and final[-1]["type"] == "run_start"
                    and final[-1]["run_file"] == vr.sup.logger.run_path.name)
            await vr.sup.abort_recipe()
        finally:
            tick.cancel()
            await asyncio.gather(tick, return_exceptions=True)

    async with VirtualReactor() as vr:
        await vr.sup.start_prestart(dict(run_name="Invalid", ar_sccm="bad"))
        c.check("invalid pre-start finishes", await wait_for(
            lambda: not vr.sup.prestart.get("running")))
        await vr.sup.recording.drain()
        invalid = vr.sup.logger.prestart_path
        c.check("invalid pre-start is closed with its error", invalid.exists()
                and not vr.sup.logger.status()["prestart"]["active"]
                and rows(invalid)[-1]["type"] == "failed"
                and any("pre-start failed" in row.get("message", "")
                        for row in rows(invalid)))

    async with VirtualReactor() as vr:
        vr.supplies["hv"].hv_on = True
        tick = await autotick(vr, period=0.02)
        try:
            await vr.sup.start_prestart(dict(run_name="Aborted", valve_delay_s=0,
                                            hold_s=0.01))
            path = vr.sup.logger.prestart_path
            await vr.sup.abort_prestart()
            await vr.sup.recording.drain()
            c.check("abort closes and retains its named file", path.exists()
                    and path.parent.name == "Aborted"
                    and rows(path)[-1]["type"] == "aborted")
        finally:
            tick.cancel()
            await asyncio.gather(tick, return_exceptions=True)

    async with VirtualReactor() as vr:
        vr.instruments["ammeter"].value = 0.001
        vr.supplies["hv"].hv_on = True
        tick = await autotick(vr, period=0.02)
        try:
            await vr.sup.start_prestart(dict(valve_delay_s=0, hold_s=0.01))
            original = vr.sup.logger.prestart_path
            c.check("unnamed pre-start gets a durable folder",
                    original.parent.name == "unnamed-prestart")
            c.check("unnamed pre-start primes", await wait_for(
                lambda: vr.sup.prestart.get("primed")))
            await vr.sup.start_ald_run(dict(run_name="NamedLater", cycles=1))
            moved = vr.sup.logger.prestart_path
            c.check("run name chosen later moves pre-start trace",
                    moved.parent.name == "NamedLater" and moved.exists()
                    and not original.exists() and rows(moved)[-1]["type"] == "run_start")
            await vr.sup.abort_recipe()
        finally:
            tick.cancel()
            await asyncio.gather(tick, return_exceptions=True)

    return c.summary()


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
