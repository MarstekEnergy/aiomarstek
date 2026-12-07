"""Tests for the command builder."""

from __future__ import annotations

import json

import pytest

from aiomarstek import (
    MODE_MANUAL,
    MarstekManualSlot,
    MarstekModeConfig,
    command_builder,
)
from aiomarstek.const import (
    CMD_BATTERY_STATUS,
    CMD_DISCOVER,
    CMD_ENERGY_DATA,
    CMD_ERR_GET,
    CMD_ES_MODE,
    CMD_ES_SET_MODE,
    CMD_ES_STATUS,
    CMD_MAX_CHARGE_POWER,
    CMD_PV_GET_STATUS,
    CMD_SYS_INFO,
    CMD_SYS_REBOOT,
    REQUEST_ID_LIMIT,
)


def _parse(command: str) -> dict[str, object]:
    """Parse a command JSON string into a dict."""
    return json.loads(command)


def test_build_command_increments_request_id() -> None:
    """Request ID increments on every built command."""
    command_builder.reset_request_id()
    first = _parse(command_builder.build_command("Test.Method"))
    second = _parse(command_builder.build_command("Test.Method"))
    assert first["id"] == 1
    assert second["id"] == 2


def test_request_id_wraps_at_the_16_bit_firmware_limit() -> None:
    """Ids must stay inside the range a device can echo back.

    The firmware stores the id in 16 bits and answers {"id": 68951} with
    {"id": 3415}; the client drops a reply whose id it is not waiting for, so
    an id past the limit makes every answer look unsolicited.
    """
    command_builder.reset_request_id()
    command_builder._request_id = REQUEST_ID_LIMIT - 1

    assert command_builder.get_next_request_id() == REQUEST_ID_LIMIT
    assert command_builder.get_next_request_id() == 1
    assert command_builder.get_next_request_id() == 2


def test_build_command_wraps_a_counter_that_already_overflowed() -> None:
    """A long-running install that crossed the limit recovers on the next id."""
    command_builder._request_id = REQUEST_ID_LIMIT + 100

    assert _parse(command_builder.build_command("Test.Method"))["id"] == 101


def test_build_command_structure() -> None:
    """A command carries id, method and params."""
    command_builder.reset_request_id()
    command = _parse(command_builder.build_command("Test.Method", {"key": "value"}))
    assert command == {"id": 1, "method": "Test.Method", "params": {"key": "value"}}


def test_build_command_defaults_to_empty_params() -> None:
    """Omitted params default to an empty object."""
    command_builder.reset_request_id()
    command = _parse(command_builder.build_command("Test.Method"))
    assert command["params"] == {}


def test_discover_command() -> None:
    """Discovery command uses the discovery method and BLE MAC zero."""
    command_builder.reset_request_id()
    command = _parse(command_builder.discover())
    assert command["method"] == CMD_DISCOVER
    assert command["params"] == {"ble_mac": "0"}


def test_get_battery_status() -> None:
    """Battery status command targets the requested device."""
    command_builder.reset_request_id()
    command = _parse(command_builder.get_battery_status(7))
    assert command["method"] == CMD_BATTERY_STATUS
    assert command["params"] == {"id": 7}


def test_get_es_status() -> None:
    """ES status command targets the requested device."""
    command_builder.reset_request_id()
    command = _parse(command_builder.get_es_status(3))
    assert command["method"] == CMD_ES_STATUS
    assert command["params"] == {"id": 3}


def test_get_es_mode() -> None:
    """ES mode command targets the requested device."""
    command_builder.reset_request_id()
    command = _parse(command_builder.get_es_mode(5))
    assert command["method"] == CMD_ES_MODE
    assert command["params"] == {"id": 5}


def test_get_pv_status() -> None:
    """PV status command targets the requested device."""
    command_builder.reset_request_id()
    command = _parse(command_builder.get_pv_status(2))
    assert command["method"] == CMD_PV_GET_STATUS
    assert command["params"] == {"id": 2}


def test_get_sys_info() -> None:
    """Sys.GetInfo reads the device's system settings (DOD, BLE, LED)."""
    command_builder.reset_request_id()
    command = _parse(command_builder.get_sys_info(4))
    assert command["method"] == CMD_SYS_INFO
    assert command["params"] == {"id": 4}


def test_set_max_charge_power_watts() -> None:
    """Set.MaxChargePower takes the charge-power cap in watts."""
    command_builder.reset_request_id()
    command = _parse(command_builder.set_max_charge_power(2500, 3))
    assert command["method"] == CMD_MAX_CHARGE_POWER
    assert command["params"] == {"id": 3, "power": 2500}


def test_get_errors() -> None:
    """Err.Get queries the device's error codes."""
    command_builder.reset_request_id()
    command = _parse(command_builder.get_errors())
    assert command["method"] == CMD_ERR_GET
    assert command["params"] == {"id": 0}


def test_get_energy_data() -> None:
    """Energy.GetData queries the day/month/total charge and discharge."""
    command_builder.reset_request_id()
    command = _parse(command_builder.get_energy_data())
    assert command["method"] == CMD_ENERGY_DATA
    assert command["params"] == {"id": 0}


def test_reboot_defaults_to_ems() -> None:
    """Sys.Reboot defaults to type 1 (EMS), the device restart."""
    command_builder.reset_request_id()
    command = _parse(command_builder.reboot())
    assert command["method"] == CMD_SYS_REBOOT
    assert command["params"] == {"id": 0, "type": 1}


def test_reboot_targets() -> None:
    """Each documented target maps to its Sys.Reboot type."""
    command_builder.reset_request_id()
    assert _parse(command_builder.reboot("inv"))["params"]["type"] == 2
    assert _parse(command_builder.reboot("bms"))["params"]["type"] == 3


def test_reboot_rejects_unknown_target() -> None:
    """An undocumented target fails before anything is sent."""
    with pytest.raises(ValueError, match="reboot target"):
        command_builder.reboot("battery")


def test_reset_request_id() -> None:
    """Resetting the counter starts IDs back at one."""
    command_builder.get_next_request_id()
    command_builder.get_next_request_id()
    command_builder.reset_request_id()
    assert command_builder.get_next_request_id() == 1


def test_set_es_mode_non_manual_payload() -> None:
    """A non-Manual mode builds the documented single config object."""
    command_builder.reset_request_id()
    command = _parse(command_builder.set_es_mode(MarstekModeConfig(mode="ai")))
    assert command["method"] == CMD_ES_SET_MODE
    config = command["params"]["config"]
    # AI mode carries an ai_cfg enable block, never a manual_cfg.
    assert "ai_cfg" in config
    assert "manual_cfg" not in config


def test_set_es_mode_manual_emits_single_object() -> None:
    """set_es_mode for Manual emits manual_cfg as the documented object.

    The readback packs all slots into one string, but ES.SetMode takes one
    slot object per command, identified by ``time_num``.
    """
    command_builder.reset_request_id()
    slot = MarstekManualSlot(
        time_num=0,
        start_time="00:00",
        end_time="06:00",
        week_set=127,
        power=800,
    )
    command = _parse(
        command_builder.set_es_mode(
            MarstekModeConfig(mode=MODE_MANUAL, manual_slots=[slot])
        )
    )
    manual_cfg = command["params"]["config"]["manual_cfg"]
    assert isinstance(manual_cfg, dict)
    assert manual_cfg["time_num"] == 0
    assert manual_cfg["power"] == 800


def test_set_es_mode_manual_rejects_a_schedule() -> None:
    """A multi-slot schedule is written one ES.SetMode per slot, not as one."""
    slots = [
        MarstekManualSlot(
            time_num=index,
            start_time="00:00",
            end_time="06:00",
            week_set=127,
            power=800,
        )
        for index in (0, 1)
    ]
    with pytest.raises(ValueError, match="one manual_cfg object per command"):
        command_builder.set_es_mode(
            MarstekModeConfig(mode=MODE_MANUAL, manual_slots=slots)
        )


def test_set_es_mode_slot_emits_single_object() -> None:
    """set_es_mode_slot emits manual_cfg as a single object (documented form)."""
    command_builder.reset_request_id()
    slot = MarstekManualSlot(
        time_num=3,
        start_time="10:00",
        end_time="12:00",
        week_set=1,
        power=500,
        manual_set=2,
    )
    command = _parse(command_builder.set_es_mode_slot(slot))
    assert command["method"] == CMD_ES_SET_MODE
    config = command["params"]["config"]
    assert config["mode"] == "Manual"
    # The documented form is a single slot object, not an array.
    assert isinstance(config["manual_cfg"], dict)
    assert config["manual_cfg"]["time_num"] == 3
