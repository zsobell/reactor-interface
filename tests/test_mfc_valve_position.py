"""MKS valve-position telemetry uses its read-only percent register."""
import asyncio
import sys
from unittest.mock import patch

from reactor.config import MfcCfg
from reactor.devices.mks_mfc import MksMfc
from tests._support import Checker


class Reply:
    def __init__(self, registers=None):
        self.registers = registers

    def isError(self):
        return self.registers is None


class Client:
    def __init__(self, regs, valve_ok=True):
        self.regs = regs
        self.valve_ok = valve_ok
        self.input_addresses = []

    async def read_input_registers(self, address, *, count, **kw):
        self.input_addresses.append(address)
        if address == self.regs.valve_pos_read and not self.valve_ok:
            return Reply()
        values = {self.regs.flow_read: 2.5,
                  self.regs.temp_read: 23.0,
                  self.regs.valve_pos_read: 37.25}
        return Reply(self.regs.encode_float(values[address]))

    async def read_holding_registers(self, address, *, count, **kw):
        return Reply(self.regs.encode_float(2.5))


async def main():
    c = Checker("test_mfc_valve_position")
    mfc = MksMfc(MfcCfg(id="ar", host="127.0.0.1"))
    mfc.full_scale_sccm = 10.0
    client = Client(mfc.regs)
    mfc._client = client

    readings = {r.key: r for r in await mfc._read_modbus("mfc.ar")}
    c.check("valve position comes from input register 0x4004",
            client.input_addresses[-1] == 0x4004)
    c.check("reported percent is not scaled from flow",
            readings["mfc.ar.valve_position"].value == 37.25
            and readings["mfc.ar.valve_position"].unit == "%")

    client.valve_ok = False
    readings = {r.key: r for r in await mfc._read_modbus("mfc.ar")}
    c.check("missing valve register does not hide valid flow",
            readings["mfc.ar.flow"].value == 2.5
            and readings["mfc.ar.valve_position"].value is None)

    mfc._client = None
    mfc._tick = 1  # skip slow identity refresh in this read
    with patch("reactor.devices.mks_mfc.http_fetch_js", return_value={
            "flow_sensor": "2.5", "setpoint": "2.5", "temp_sensor": "23",
            "valve_command": "1200"}):
        readings = {r.key: r for r in await mfc.read()}
    c.check("HTTP raw drive is not mislabelled as percent",
            readings["mfc.ar.valve_raw"].value == 1200
            and readings["mfc.ar.valve_position"].value is None)
    return c.summary()


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
