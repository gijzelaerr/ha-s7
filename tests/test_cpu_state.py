"""Tests for the CPU state sensor."""

from __future__ import annotations

import random
import time
from collections.abc import Generator
from ctypes import c_char
from typing import Any

import pytest
from homeassistant.components.sensor import SensorDeviceClass
from homeassistant.const import STATE_UNKNOWN
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant.common import MockConfigEntry
from s7commplus import CPUState as CommPlusCPUState
from snap7.server import Server as LegacyServer
from snap7.type import SrvArea

from custom_components.s7.const import (
    CONF_HOST,
    CONF_PORT,
    CONF_PROTOCOL,
    CONF_RACK,
    CONF_SLOT,
    CONF_TAGS,
    DOMAIN,
    PROTOCOL_S7COMMPLUS,
)


async def _setup(hass: HomeAssistant, port: int, **extra: object) -> MockConfigEntry:
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={
            CONF_HOST: "127.0.0.1",
            CONF_RACK: 0,
            CONF_SLOT: 0,
            CONF_PORT: port,
            CONF_TAGS: ["DB1.DBW4:INT"],
            **extra,
        },
        unique_id=f"127.0.0.1:{port}:cpu-state",
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


def _state(hass: HomeAssistant, entry: MockConfigEntry) -> str:
    registry = er.async_get(hass)
    entity_id = registry.async_get_entity_id("sensor", DOMAIN, f"{entry.runtime_data.plc_id}_diag_cpu_state")
    assert entity_id is not None
    state = hass.states.get(entity_id)
    assert state is not None
    assert state.attributes["device_class"] == SensorDeviceClass.ENUM
    assert state.attributes["options"] == ["run", "stop"]
    return state.state


async def test_cpu_state_follows_the_plc_on_classic_s7(hass: HomeAssistant, s7_server) -> None:
    """The sensor shows Run, then Stop once the CPU stops, on the classic protocol."""
    server, port, _ = s7_server
    entry = await _setup(hass, port)
    assert _state(hass, entry) == "run"

    server.set_cpu_status(4)  # STOP
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()
    assert _state(hass, entry) == "stop"
    # A stopped CPU still answers reads, so the tags stay available.
    assert entry.runtime_data.data["DB1.DBW4:INT"] == 42

    server.set_cpu_status(0)  # the CPU reports neither Run nor Stop
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()
    assert _state(hass, entry) == STATE_UNKNOWN

    await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()


class _SilentCpuStateServer(LegacyServer):
    """A classic S7 server that does not answer the CPU state question (SZL 0x0424).

    A LOGO! 0BA8 reads and writes tags but neither answers nor refuses it (#88).
    """

    def __init__(self) -> None:
        super().__init__()
        self.cpu_state_requests = 0

    def _handle_szl(self, request: dict[str, Any], userdata_params: dict[str, Any], client_address: Any) -> bytes:
        if request.get("data", {}).get("data", b"")[:2] == b"\x04\x24":
            self.cpu_state_requests += 1
            return b""  # nothing is sent back
        return super()._handle_szl(request, userdata_params, client_address)


@pytest.fixture
def silent_cpu_state_server() -> Generator[tuple[_SilentCpuStateServer, int]]:
    server = _SilentCpuStateServer()
    db1_data = bytearray(100)
    db1_data[5] = 42  # DB1.DBW4 = 42 (INT)
    server.register_area(SrvArea.DB, 1, (c_char * 100).from_buffer(db1_data))
    port = random.randint(20000, 30000)
    server.start(tcp_port=port)
    time.sleep(0.2)
    yield server, port
    server.stop()
    server.destroy()


async def test_cpu_state_left_unknown_when_the_plc_does_not_answer(
    hass: HomeAssistant, silent_cpu_state_server: tuple[_SilentCpuStateServer, int]
) -> None:
    """A PLC that ignores the CPU state question still has its tags read (#88).

    The question times out once, the sensor stays unknown, and later polls
    neither ask again nor fail.
    """
    server, port = silent_cpu_state_server
    entry = await _setup(hass, port)
    assert entry.runtime_data.last_update_success
    assert entry.runtime_data.data["DB1.DBW4:INT"] == 42
    assert _state(hass, entry) == STATE_UNKNOWN
    assert server.cpu_state_requests == 1

    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()
    assert entry.runtime_data.last_update_success
    assert entry.runtime_data.data["DB1.DBW4:INT"] == 42
    assert server.cpu_state_requests == 1

    await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()


async def test_cpu_state_follows_the_plc_on_s7commplus(hass: HomeAssistant, s7commplus_server) -> None:
    """The sensor shows Run, then Stop once the CPU stops, on S7CommPlus."""
    server, port = s7commplus_server
    entry = await _setup(hass, port, **{CONF_PROTOCOL: PROTOCOL_S7COMMPLUS})
    assert _state(hass, entry) == "run"

    server.cpu_state = CommPlusCPUState.STOP
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()
    assert _state(hass, entry) == "stop"

    await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
