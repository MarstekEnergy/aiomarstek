"""Command builder for Marstek devices."""

from __future__ import annotations

import json
from datetime import datetime
from typing import Any

from .const import (
    CMD_BATTERY_STATUS,
    CMD_BLE_ADV,
    CMD_BLE_STATUS,
    CMD_DISCOVER,
    CMD_DOD_SET,
    CMD_EM_STATUS,
    CMD_ENERGY_DATA,
    CMD_ERR_GET,
    CMD_ES_MODE,
    CMD_ES_SET_MODE,
    CMD_ES_STATUS,
    CMD_FACTORY_RESET,
    CMD_LED_CTRL,
    CMD_MAX_CHARGE_POWER,
    CMD_PV_GET_STATUS,
    CMD_SET_VER,
    CMD_SYS_INFO,
    CMD_SYS_REBOOT,
    CMD_TIME_GET,
    CMD_TIME_SET,
    CMD_WIFI_STATUS,
    REBOOT_TARGETS,
    REQUEST_ID_LIMIT,
)
from .models import MarstekManualSlot, MarstekModeConfig

_request_id = 0


def get_next_request_id() -> int:
    """Get next request ID, wrapped where the firmware can still echo it.

    A Marstek device stores the id in a 16-bit field and answers a request
    carrying ``{"id": 68951}`` with ``{"id": 3415}`` -- the request id modulo
    65536, result intact. The client resolves a reply by looking its id up in
    the pending table, so an id past 65535 makes every reply look unsolicited
    and be dropped: the device keeps answering while the client sees only
    timeouts. Wrapping at :data:`REQUEST_ID_LIMIT` keeps the echoed id
    matchable. The counter is only a tag, and never more than a handful of
    requests are in flight, so reusing low ids after the wrap cannot deliver a
    reply to the wrong waiter.
    """
    global _request_id
    _request_id = _request_id % REQUEST_ID_LIMIT + 1
    return _request_id


def reset_request_id() -> None:
    """Reset request ID counter.

    .. warning::

        Intended for tests and fresh initialization only. It MUST NOT be
        called while any request is in flight. ``MarstekUDPClient`` keys its
        pending responses by request id, so resetting the counter to zero
        makes the next :func:`build_command` reuse ids that may still be
        awaited: a response to the new request would then resolve an older
        Future, or the new request's Future would overwrite the older entry in
        the pending table, delivering a reply to the wrong caller (or leaving
        the original waiter stuck until its timeout). Ensure no
        ``MarstekUDPClient`` is active -- equivalently, that its
        ``_pending_requests`` and ``_broadcast_responses`` are empty -- before
        calling.
    """
    global _request_id
    _request_id = 0


def build_command(method: str, params: dict[str, Any] | None = None) -> str:
    """Build command JSON string.

    The wire format has no authentication: a packet is only ``id``, ``method``
    and ``params``, with no token, nonce or signature, and the device is not
    known to verify who sent it. The trust boundary is therefore the network —
    any host that can reach the device port can issue every command here,
    including ``ES.SetMode`` and ``FactoryReset``. Keep devices on a segment
    that only trusted hosts can reach; see the README's security section.
    """
    command = {
        "id": get_next_request_id(),
        "method": method,
        "params": params or {},
    }
    return json.dumps(command)


def discover() -> str:
    """Device discovery command."""
    return build_command(CMD_DISCOVER, {"ble_mac": "0"})


def get_battery_status(device_id: int = 0) -> str:
    """Battery status query command."""
    return build_command(CMD_BATTERY_STATUS, {"id": device_id})


def get_es_status(device_id: int = 0) -> str:
    """Get device power status and statistics command."""
    return build_command(CMD_ES_STATUS, {"id": device_id})


def get_es_mode(device_id: int = 0) -> str:
    """Get device operating mode and battery info command."""
    return build_command(CMD_ES_MODE, {"id": device_id})


def get_pv_status(device_id: int = 0) -> str:
    """Get device PV status command."""
    return build_command(CMD_PV_GET_STATUS, {"id": device_id})


def get_wifi_status(device_id: int = 0) -> str:
    """Get device network information command."""
    return build_command(CMD_WIFI_STATUS, {"id": device_id})


def get_ble_status(device_id: int = 0) -> str:
    """Get device Bluetooth connection status command."""
    return build_command(CMD_BLE_STATUS, {"id": device_id})


def get_em_status(device_id: int = 0) -> str:
    """Get energy meter / CT status command."""
    return build_command(CMD_EM_STATUS, {"id": device_id})


def get_sys_info(device_id: int = 0) -> str:
    """Get system settings (DOD, Bluetooth lock, LED, firmware versions)."""
    return build_command(CMD_SYS_INFO, {"id": device_id})


def get_errors(device_id: int = 0) -> str:
    """Get the device's current error codes (EMS, BMS, INV, MPPT)."""
    return build_command(CMD_ERR_GET, {"id": device_id})


def get_energy_data(device_id: int = 0) -> str:
    """Get cumulative charge/discharge energy for today, this month and total."""
    return build_command(CMD_ENERGY_DATA, {"id": device_id})


def get_time(device_id: int = 0) -> str:
    """Get the device wall clock (year..second, no timezone)."""
    return build_command(CMD_TIME_GET, {"id": device_id})


def reboot(target: str = "ems", device_id: int = 0) -> str:
    """Build a Sys.Reboot command for the given target (ems, inv or bms)."""
    try:
        reboot_type = REBOOT_TARGETS[target]
    except KeyError as err:
        raise ValueError(
            f"reboot target must be one of {', '.join(REBOOT_TARGETS)}, got {target!r}"
        ) from err
    return build_command(CMD_SYS_REBOOT, {"id": device_id, "type": reboot_type})


def set_es_mode(config: MarstekModeConfig, device_id: int = 0) -> str:
    """Build an ES.SetMode command for the given mode config.

    For non-Manual modes this is the command to send. The Open API documents
    ``manual_cfg`` as a single slot object identified by ``time_num``, so a
    Manual config must hold exactly one slot here; a full schedule is sent
    one ES.SetMode per slot via :func:`set_es_mode_slot` (which
    :meth:`MarstekUDPClient.set_device_mode` does).
    """
    return build_command(
        CMD_ES_SET_MODE, {"id": device_id, "config": config.to_payload()}
    )


def set_es_mode_slot(slot: MarstekManualSlot, device_id: int = 0) -> str:
    """Build a single-slot Manual-mode ES.SetMode command.

    The Open API documents ``manual_cfg`` as a single slot object
    identified by ``time_num`` (0-9), so a Manual schedule is set one
    slot at a time rather than as one array-valued command.
    """
    return build_command(
        CMD_ES_SET_MODE,
        {
            "id": device_id,
            "config": {"mode": "Manual", "manual_cfg": slot.to_payload()},
        },
    )


def set_es_manual_mode(device_id: int = 0) -> str:
    """Switch to Manual without rewriting the stored schedule.

    ES.SetMode accepts the mode on its own: ``manual_cfg`` is optional, and
    omitting it keeps whatever time slots the device already holds. This is
    what selecting the Manual work mode means -- it must not touch the
    user's schedule.
    """
    return build_command(
        CMD_ES_SET_MODE, {"id": device_id, "config": {"mode": "Manual"}}
    )


def set_dod(value: int, device_id: int = 0) -> str:
    """Set discharge depth command (valid range 30-88)."""
    return build_command(CMD_DOD_SET, {"id": device_id, "value": value})


def set_ble_adv(enabled: bool, device_id: int = 0) -> str:
    """Set Bluetooth advertising command.

    Ble.Adv controls the device's Bluetooth lock (Ble_block); its
    ``enable`` parameter refers to the lock, not to advertising:
    0 enables the lock (advertising off) and 1 disables the lock
    (advertising on), so ``enabled=True`` sends 1.
    """
    return build_command(CMD_BLE_ADV, {"id": device_id, "enable": 1 if enabled else 0})


def set_led(on: bool, device_id: int = 0) -> str:
    """Set front-panel LED command (state 1: on, 0: off)."""
    return build_command(CMD_LED_CTRL, {"id": device_id, "state": 1 if on else 0})


def set_power_version(version: int, device_id: int = 0) -> str:
    """Set charge and discharge power version command, in watts."""
    return build_command(CMD_SET_VER, {"id": device_id, "version": version})


def set_max_charge_power(power: int, device_id: int = 0) -> str:
    """Set the maximum battery charge power command, in watts."""
    return build_command(CMD_MAX_CHARGE_POWER, {"id": device_id, "power": power})


def set_time(moment: datetime, device_id: int = 0) -> str:
    """Set the device wall clock (Time.Set).

    ``moment`` is written field by field: the command has no timezone field,
    so the device stores exactly these values and schedules against them.
    Callers pass the local wall clock, not an aware or UTC datetime.
    """
    return build_command(
        CMD_TIME_SET,
        {
            "id": device_id,
            "year": moment.year,
            "month": moment.month,
            "day": moment.day,
            "hour": moment.hour,
            "minute": moment.minute,
            "second": moment.second,
        },
    )


def factory_reset(keep_accumulated_data: bool = False, device_id: int = 0) -> str:
    """Factory reset command.

    Type 1 clears accumulated data, type 2 keeps it.
    """
    return build_command(
        CMD_FACTORY_RESET,
        {"id": device_id, "type": 2 if keep_accumulated_data else 1},
    )
