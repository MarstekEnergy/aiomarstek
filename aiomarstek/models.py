"""Models for Marstek devices."""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass, replace
from ipaddress import IPv4Address
from typing import Final, TypeAlias

from .const import POWER_VERSION_CODES

MarstekDeviceVersion: TypeAlias = int | str
MarstekStatusNumber: TypeAlias = int | float
MarstekStatusValue: TypeAlias = MarstekStatusNumber | str

MODE_AUTO: Final = "auto"
MODE_AI: Final = "ai"
MODE_MANUAL: Final = "manual"
MODE_PASSIVE: Final = "passive"
MODE_UPS: Final = "ups"

# Normalized mode names (library-facing) mapped to the spellings the Open API
# expects in an ES.SetMode "mode" field.
_DEVICE_MODE_MAP = {
    0: "auto",
    1: "ai",
    2: "manual",
    3: "passive",
    4: "ups",
}
_MODE_API_SPELLING = {
    "auto": "Auto",
    "ai": "AI",
    "manual": "Manual",
    "passive": "Passive",
    "ups": "UPS",
}
_PV_STATE_MAP = {0: "standby", 1: "working"}

# Manual mode supports ten time slots on Venus A/C/D/E and six on Venus E mini.
MANUAL_SLOT_MAX: Final = 9
MANUAL_SLOT_MINI_MAX: Final = 5

# manual_set values documented for Venus E mini time slots.
MANUAL_SET_DISABLE: Final = 0
MANUAL_SET_CHARGE: Final = 1
MANUAL_SET_DISCHARGE: Final = 2
MANUAL_SET_AUTO: Final = 3

# A battery level this high cannot drop to 0 % within one poll.
SOC_GLITCH_FLOOR: Final = 10
# Polls in a row reporting 0 % after which the reading is accepted as real,
# so a device that is really empty is not held at its last level forever.
ZERO_SOC_POLLS: Final = 3


@dataclass(frozen=True, slots=True)
class FieldUnit:
    """Unit scale of one numeric reply field.

    ``api_field`` is the property name in the reply, which is not always the
    status field name (``battery_total_input_energy`` comes from
    ``bat_total_input_energy``). ``api_unit`` is the scale reported by the
    reply and ``factor`` converts the raw reply value to ``unit``, the unit of
    the normalized ``MarstekDeviceStatus`` field.
    """

    api_field: str
    factor: int | float
    api_unit: str
    unit: str


# Reply scales of the energy counters (Bat.GetStatus, ES.GetStatus, ES.GetMode,
# EM.GetStatus, Energy.GetData).
#
# The scales are deliberately uneven, which is why they live in one table
# instead of in prose: the same instant is reported as 0.01 kWh by
# ES.GetStatus/Energy.GetData, 0.1 kWh by Bat.GetStatus, 0.1 Wh by the CT
# counters and plain Wh by the grid/backup totals. Everything is normalized to
# Wh so callers can add counters without knowing the source interface.
#
# Two details worth noting:
# * EM.GetStatus CT counters are in 0.1 Wh: a measured raw 2306800 is 230.68
#   kWh, matching the same counter in ES.GetMode (Auto and AI mode only).
# * backup_input_energy/backup_output_energy are in 0.001 kWh, i.e. Wh, so they
#   are passed through unchanged.
#
# The counters are also *not* the same quantity: Bat.GetStatus reports
# battery-side throughput, whereas Energy.GetData reports grid-side energy --
# total_charge equals ES.GetStatus.total_grid_input_energy / 10 for the same
# device and instant. Only the battery totals measure what the cells moved.
FIELD_UNITS: Final[dict[str, FieldUnit]] = {
    # ES.GetStatus
    "total_pv_energy": FieldUnit("total_pv_energy", 10, "0.01 kWh", "Wh"),
    "total_grid_output_energy": FieldUnit("total_grid_output_energy", 1, "Wh", "Wh"),
    "total_grid_input_energy": FieldUnit("total_grid_input_energy", 1, "Wh", "Wh"),
    "total_load_energy": FieldUnit("total_load_energy", 1, "Wh", "Wh"),
    # EM.GetStatus CT counters (ES.GetMode repeats them, but only in Auto/AI)
    "ct_input_energy": FieldUnit("input_energy", 0.1, "0.1 Wh", "Wh"),
    "ct_output_energy": FieldUnit("output_energy", 0.1, "0.1 Wh", "Wh"),
    # Bat.GetStatus: battery-side lifetime totals
    "battery_total_input_energy": FieldUnit(
        "bat_total_input_energy", 100, "0.1 kWh", "Wh"
    ),
    "battery_total_output_energy": FieldUnit(
        "bat_total_output_energy", 100, "0.1 kWh", "Wh"
    ),
    "backup_input_energy": FieldUnit("backup_input_energy", 1, "0.001 kWh", "Wh"),
    "backup_output_energy": FieldUnit("backup_output_energy", 1, "0.001 kWh", "Wh"),
    # Energy.GetData: grid-side day/month/lifetime counters
    "energy_day_charge": FieldUnit("day_charge", 10, "0.01 kWh", "Wh"),
    "energy_day_discharge": FieldUnit("day_discharge", 10, "0.01 kWh", "Wh"),
    "energy_month_charge": FieldUnit("mon_charge", 10, "0.01 kWh", "Wh"),
    "energy_month_discharge": FieldUnit("mon_discharge", 10, "0.01 kWh", "Wh"),
    "energy_total_charge": FieldUnit("total_charge", 10, "0.01 kWh", "Wh"),
    "energy_total_discharge": FieldUnit("total_discharge", 10, "0.01 kWh", "Wh"),
}

# Lifetime counters that only ever grow on a healthy device; the Open API
# documents them as cumulative totals that only a factory reset clears. Their
# uneven reply scales are in FIELD_UNITS, normalized to Wh before they reach
# this module, so a drop is a firmware glitch rather than a unit change.
MONOTONIC_KEYS: Final = (
    "total_pv_energy",
    "total_grid_output_energy",
    "total_grid_input_energy",
    "total_load_energy",
    "ct_input_energy",
    "ct_output_energy",
    # Battery and Energy.GetData lifetime counters. Unlike the day/month
    # counters (which reset at midnight/month rollover), these only ever grow.
    "battery_total_input_energy",
    "battery_total_output_energy",
    "backup_input_energy",
    "backup_output_energy",
    "energy_total_charge",
    "energy_total_discharge",
)
# Polls in a row a counter has to stay below its previous reading before the
# drop is accepted as a real reset: a single dip is a device glitch, which
# would otherwise show up as a phantom meter reset in accumulating stats.
FALLING_ENERGY_POLLS: Final = 2


@dataclass(frozen=True, slots=True)
class MarstekDeviceInfo:
    """Normalized device information returned by a Marstek device."""

    id: object | None
    device_type: str
    version: MarstekDeviceVersion
    wifi_name: str
    ip: str
    wifi_mac: str
    ble_mac: str
    mac: str

    @classmethod
    def from_response(
        cls, device_info: Mapping[str, object], host: str | None = None
    ) -> MarstekDeviceInfo:
        """Parse a device discovery or information response."""
        wifi_mac = _string_value(device_info.get("wifi_mac"))
        ble_mac = _string_value(device_info.get("ble_mac"))

        return cls(
            id=device_info.get("id"),
            device_type=_string_value(
                device_info.get("device_type", device_info.get("device")), "Unknown"
            ),
            version=_version_value(device_info.get("version", device_info.get("ver"))),
            wifi_name=_string_value(device_info.get("wifi_name")),
            ip=normalize_ip_address(_string_value(device_info.get("ip") or host)),
            wifi_mac=wifi_mac,
            ble_mac=ble_mac,
            mac=_string_value(device_info.get("mac")) or ble_mac,
        )

    @property
    def stable_id(self) -> str:
        """Return the stable hardware identifier for the device."""
        return self.mac or self.ble_mac


@dataclass(frozen=True, slots=True)
class MarstekManualSlot:
    """A single Manual-mode time slot for the ES.SetMode command."""

    time_num: int
    start_time: str
    end_time: str
    week_set: int
    power: int
    enable: bool = True
    manual_set: int | None = None

    def __post_init__(self) -> None:
        """Validate slot fields within their documented ranges."""
        if not 0 <= self.time_num <= MANUAL_SLOT_MAX:
            raise ValueError(
                f"time_num must be 0..{MANUAL_SLOT_MAX}, got {self.time_num}"
            )
        if self.week_set < 0:
            raise ValueError(f"week_set must be non-negative, got {self.week_set}")
        if not self.start_time or not self.end_time:
            raise ValueError("start_time and end_time must be non-empty")
        if self.manual_set is not None and self.manual_set not in (
            MANUAL_SET_DISABLE,
            MANUAL_SET_CHARGE,
            MANUAL_SET_DISCHARGE,
            MANUAL_SET_AUTO,
        ):
            raise ValueError(f"manual_set must be one of 0..3, got {self.manual_set}")

    def to_payload(self) -> dict[str, object]:
        """Return the manual_cfg entry for this slot."""
        payload: dict[str, object] = {
            "time_num": self.time_num,
            "start_time": self.start_time,
            "end_time": self.end_time,
            "week_set": self.week_set,
            "power": self.power,
            "enable": 1 if self.enable else 0,
        }
        if self.manual_set is not None:
            payload["manual_set"] = self.manual_set
        return payload


def _manual_cfg_int(value: object) -> int:
    """Parse one numeric ``manual_cfg`` field, tolerating ``"2500.0"``."""
    text = str(value).strip()
    try:
        return int(text)
    except ValueError:
        return int(float(text))


def _manual_cfg_time(value: object) -> str | None:
    """Normalize an ``hh:mm`` field to zero-padded 24-hour notation."""
    try:
        hours_text, minutes_text = str(value).split(":")
        hours, minutes = int(hours_text), int(minutes_text)
    except (TypeError, ValueError):
        return None
    if not (0 <= hours <= 23 and 0 <= minutes <= 59):
        return None
    return f"{hours:02d}:{minutes:02d}"


def _manual_cfg_enable(value: object) -> bool:
    """Read an ``enable`` field, accepting bools, 0/1 and "0"/"1"."""
    if isinstance(value, bool):
        return value
    try:
        return _manual_cfg_int(value) != 0
    except (ValueError, OverflowError):
        return True


def _manual_slot_from_mapping(data: Mapping[str, object]) -> MarstekManualSlot | None:
    """Build one slot from a flat Rev 4.0-style ``manual_cfg`` object.

    Rev 4.0 documented the readback as a single slot object with
    ``time_num``/``start_time``/``end_time``/``week_set``/``power``/
    ``enable`` fields; accepting that shape keeps a firmware which still
    answers in it readable.
    """
    try:
        time_num = _manual_cfg_int(data["time_num"])
        week_set = _manual_cfg_int(data["week_set"])
        power = _manual_cfg_int(data["power"])
    except (KeyError, TypeError, ValueError, OverflowError):
        return None
    start_time = _manual_cfg_time(data.get("start_time"))
    end_time = _manual_cfg_time(data.get("end_time"))
    if start_time is None or end_time is None:
        return None
    try:
        return MarstekManualSlot(
            time_num=time_num,
            start_time=start_time,
            end_time=end_time,
            week_set=week_set & 0x7F,
            power=power,
            enable=_manual_cfg_enable(data.get("enable", 1)),
        )
    except ValueError:
        return None


def parse_manual_cfg(value: object) -> tuple[MarstekManualSlot, ...]:
    """Parse the ES.GetMode ``manual_cfg`` readback into time slots.

    ES.GetMode packs every Manual time slot into one string instead of
    returning objects::

        tim_<time_num>:<start h>|<start m>|<end h>|<end m>|<week_set>|<power>|<enable>

    Slots are separated by whitespace, ``time_num`` lives in the ``tim_``
    prefix, and the fields follow the SetMode ``manual_cfg`` table with each
    ``hh:mm`` expanded into hour and minute. The Open API does not describe
    this serialization; the order is derived from that field table and
    confirmed by the reply example (``week_set`` is 127 and only the last
    slot has ``enable`` 1). ``power`` stays signed: ``manual_set`` no longer
    exists, so the sign is the only carrier of charge/discharge direction.

    A ``dict`` is accepted as well, both the Rev 4.0 flat slot object and a
    whole ES.GetMode result that carries those fields at the top level. A
    result that still wraps the readback in ``manual_cfg`` is unwrapped
    first.

    Malformed entries are skipped so one unexpected token cannot hide the
    remaining slots; duplicate ``time_num`` keeps the first occurrence.
    """
    if isinstance(value, Mapping):
        if "manual_cfg" in value:
            return parse_manual_cfg(value["manual_cfg"])
        slot = _manual_slot_from_mapping(value)
        return (slot,) if slot is not None else ()
    if not isinstance(value, str):
        return ()

    slots: list[MarstekManualSlot] = []
    seen: set[int] = set()
    for token in value.split():
        name, separator, payload = token.partition(":")
        if not separator or not name.startswith("tim_"):
            continue
        prefix = name[len("tim_") :]
        if not prefix.isdigit():
            continue
        time_num = int(prefix)
        if time_num in seen or not 0 <= time_num <= MANUAL_SLOT_MAX:
            continue
        fields = payload.split("|")
        if len(fields) != 7:
            continue
        try:
            (
                start_hour,
                start_minute,
                end_hour,
                end_minute,
                week_set,
                power,
                enable,
            ) = (_manual_cfg_int(field) for field in fields)
        except (ValueError, OverflowError):
            continue
        if not (0 <= start_hour <= 23 and 0 <= start_minute <= 59):
            continue
        if not (0 <= end_hour <= 23 and 0 <= end_minute <= 59):
            continue
        slots.append(
            MarstekManualSlot(
                time_num=time_num,
                start_time=f"{start_hour:02d}:{start_minute:02d}",
                end_time=f"{end_hour:02d}:{end_minute:02d}",
                week_set=week_set & 0x7F,
                power=power,
                enable=enable != 0,
            )
        )
        seen.add(time_num)

    slots.sort(key=lambda slot: slot.time_num)
    return tuple(slots)


@dataclass(frozen=True, slots=True)
class MarstekPassiveConfig:
    """Passive mode parameters for the ES.SetMode command."""

    power: int
    cd_time: int


@dataclass(frozen=True, slots=True)
class MarstekModeConfig:
    """Operating mode configuration for the ES.SetMode command."""

    mode: str
    manual_slots: tuple[MarstekManualSlot, ...] = ()
    passive: MarstekPassiveConfig | None = None
    ups_enabled: bool = True

    def __post_init__(self) -> None:
        """Validate the mode and its required sub-configuration."""
        if self.mode not in _MODE_API_SPELLING:
            raise ValueError(
                f"mode must be one of {', '.join(_MODE_API_SPELLING)}, "
                f"got {self.mode!r}"
            )
        if self.mode == MODE_MANUAL and not self.manual_slots:
            raise ValueError("manual mode requires at least one manual slot")
        if self.mode == MODE_PASSIVE and self.passive is None:
            raise ValueError("passive mode requires a passive config")

    def to_payload(self) -> dict[str, object]:
        """Return the ES.SetMode "config" object."""
        mode = _MODE_API_SPELLING.get(self.mode, self.mode)
        config: dict[str, object] = {"mode": mode}
        if self.mode == MODE_AUTO:
            config["auto_cfg"] = {"enable": 1}
        elif self.mode == MODE_AI:
            config["ai_cfg"] = {"enable": 1}
        elif self.mode == MODE_MANUAL:
            # ES.SetMode takes one manual_cfg object per command, identified by
            # its time_num; a schedule is written one slot at a time.
            if len(self.manual_slots) != 1:
                raise ValueError(
                    "ES.SetMode carries one manual_cfg object per command; "
                    "use set_es_mode_slot() for each slot of a schedule"
                )
            config["manual_cfg"] = self.manual_slots[0].to_payload()
        elif self.mode == MODE_PASSIVE and self.passive is not None:
            config["passive_cfg"] = {
                "power": self.passive.power,
                "cd_time": self.passive.cd_time,
            }
        elif self.mode == MODE_UPS:
            config["ups_cfg"] = {"enable": 1 if self.ups_enabled else 0}
        return config


@dataclass(frozen=True, slots=True)
class MarstekDeviceStatus:
    """Normalized status data returned by a Marstek device."""

    device_ip: str
    battery_soc: MarstekStatusNumber | None = None
    battery_power: MarstekStatusNumber | None = None
    device_mode: str | None = None
    battery_status: str | None = None
    pv1_power: MarstekStatusNumber | None = None
    pv1_voltage: MarstekStatusNumber | None = None
    pv1_current: MarstekStatusNumber | None = None
    pv1_state: str | None = None
    pv2_power: MarstekStatusNumber | None = None
    pv2_voltage: MarstekStatusNumber | None = None
    pv2_current: MarstekStatusNumber | None = None
    pv2_state: str | None = None
    pv3_power: MarstekStatusNumber | None = None
    pv3_voltage: MarstekStatusNumber | None = None
    pv3_current: MarstekStatusNumber | None = None
    pv3_state: str | None = None
    pv4_power: MarstekStatusNumber | None = None
    pv4_voltage: MarstekStatusNumber | None = None
    pv4_current: MarstekStatusNumber | None = None
    pv4_state: str | None = None
    total_pv_energy: MarstekStatusNumber | None = None
    total_grid_output_energy: MarstekStatusNumber | None = None
    total_grid_input_energy: MarstekStatusNumber | None = None
    total_load_energy: MarstekStatusNumber | None = None
    # ES.GetStatus additional fields
    battery_capacity: MarstekStatusNumber | None = None
    pv_power: MarstekStatusNumber | None = None
    ongrid_power: MarstekStatusNumber | None = None
    offgrid_power: MarstekStatusNumber | None = None
    # EM.GetStatus CT fields. ES.GetMode repeats the same values, but only
    # documents them as valid in Auto and AI mode, so EM.GetStatus is the
    # single source of truth (see with_es_mode_response).
    ct_state: bool | None = None
    a_power: MarstekStatusNumber | None = None
    b_power: MarstekStatusNumber | None = None
    c_power: MarstekStatusNumber | None = None
    total_power: MarstekStatusNumber | None = None
    ct_input_energy: MarstekStatusNumber | None = None
    ct_output_energy: MarstekStatusNumber | None = None
    # Bat.GetStatus fields. The capacities are plain Wh in the reply and are
    # passed through unscaled; the state of health and the SOC are percentages.
    battery_temperature: MarstekStatusNumber | None = None
    battery_remaining_capacity: MarstekStatusNumber | None = None
    battery_rated_capacity: MarstekStatusNumber | None = None
    battery_soh: MarstekStatusNumber | None = None
    # Lifetime battery energy counters (battery-side throughput), normalized to
    # Wh from their documented scales (see FIELD_UNITS).
    battery_total_input_energy: MarstekStatusNumber | None = None
    battery_total_output_energy: MarstekStatusNumber | None = None
    backup_input_energy: MarstekStatusNumber | None = None
    backup_output_energy: MarstekStatusNumber | None = None
    charge_permission: bool | None = None
    discharge_permission: bool | None = None
    # Sys.GetInfo fields
    dod: MarstekStatusNumber | None = None
    # Bluetooth lock and front-panel LED: the same settings Ble.Adv and
    # Led.Ctrl write, so the controls finally have a readable state.
    bluetooth_advertising: bool | None = None
    led: bool | None = None
    # Sys.GetInfo reports the power version as a code; ``power_version`` maps
    # it to the watt figure Set.Ver takes (see POWER_VERSION_CODES).
    power_version_code: MarstekStatusNumber | None = None
    ems_version: MarstekStatusNumber | None = None
    boot_version: MarstekStatusNumber | None = None
    bms_version: MarstekStatusNumber | None = None
    inverter_version: MarstekStatusNumber | None = None
    # Err.Get fields, parsed from the firmware's hexadecimal strings
    ems_error: int | None = None
    bms_error: int | None = None
    inv_error: int | None = None
    mppt_error: int | None = None
    # Energy.GetData fields (grid-side energy, not battery throughput),
    # normalized to Wh from their documented scale (see FIELD_UNITS).
    energy_day_charge: MarstekStatusNumber | None = None
    energy_day_discharge: MarstekStatusNumber | None = None
    energy_month_charge: MarstekStatusNumber | None = None
    energy_month_discharge: MarstekStatusNumber | None = None
    energy_total_charge: MarstekStatusNumber | None = None
    energy_total_discharge: MarstekStatusNumber | None = None
    # Wifi.GetStatus fields
    wifi_ssid: str | None = None
    wifi_rssi: MarstekStatusNumber | None = None
    wifi_ip: str | None = None
    wifi_gateway: str | None = None
    wifi_netmask: str | None = None
    wifi_dns: str | None = None
    # BLE.GetStatus fields
    ble_state: str | None = None
    # Signed battery power straight from ES.GetStatus: positive while charging,
    # negative while discharging. ``battery_power`` remains the unsigned
    # magnitude for existing consumers; charts use this field for direction.
    # Kept at the end so existing positional construction stays compatible.
    bat_power: MarstekStatusNumber | None = None
    # Manual-mode time slots reported by ES.GetMode. ``None`` means no Manual
    # reply has been seen yet; ``()`` is a Manual reply that reported none.
    # Kept after ``bat_power`` so positional construction stays compatible.
    manual_slots: tuple[MarstekManualSlot, ...] | None = None
    # Sys.GetInfo.max_charge_power: the charge power cap the device is set to,
    # in watts. Set.MaxChargePower writes it; None on firmware that omits it.
    max_charge_power: MarstekStatusNumber | None = None

    def with_es_mode_response(
        self, response: Mapping[str, object]
    ) -> MarstekDeviceStatus:
        """Return status updated with an ES.GetMode response.

        ES.GetMode repeats the CT clamp readings (``ct_state``, phase/total
        power and input/output energy), but the Open API documents those
        fields as valid in Auto and AI mode only, and the same values arrive
        from EM.GetStatus in every mode. The energy meter is therefore the
        single source of truth for the CT fields: this method deliberately
        ignores them, so an inapplicable or stale ES.GetMode copy can never
        overwrite an EM reading.

        The Manual time slots (``manual_cfg``) are parsed with
        :func:`parse_manual_cfg`. Only a Manual reply carries them, so a mode
        reply without the field keeps the previous schedule instead of
        clearing it; an explicit empty reply stores an empty tuple.
        """
        battery_soc = _response_number(response, "bat_soc", self.battery_soc)
        ongrid_power = _response_number(response, "ongrid_power", self.ongrid_power)
        offgrid_power = _response_number(response, "offgrid_power", self.offgrid_power)
        device_mode = _response_mode(response, "mode", self.device_mode)

        manual_slots = self.manual_slots
        if "manual_cfg" in response:
            manual_slots = parse_manual_cfg(response["manual_cfg"])
        elif "time_num" in response and "start_time" in response:
            # Rev 4.0 readback: the slot fields sit at the top level.
            manual_slots = parse_manual_cfg(response)

        # ES.GetMode repeats ongrid_power, but that is the grid-tied reading:
        # its positive sign means exporting, the opposite of bat_power's, and
        # its magnitude is grid-side rather than battery-side. Once
        # ES.GetStatus has reported bat_power, keep the direction and magnitude
        # derived from it; only devices without bat_power fall back to the
        # grid reading.
        battery_status = self.battery_status
        battery_power = self.battery_power
        if self.bat_power is None:
            if "ongrid_power" in response:
                if ongrid_power is None:
                    battery_status = None
                elif ongrid_power > 0:
                    battery_status = "selling"
                elif ongrid_power < 0:
                    battery_status = "charging"
                else:
                    battery_status = "idle"
            if ongrid_power is not None:
                battery_power = abs(ongrid_power)

        return replace(
            self,
            battery_soc=battery_soc,
            battery_power=battery_power,
            device_mode=device_mode,
            battery_status=battery_status,
            ongrid_power=ongrid_power,
            offgrid_power=offgrid_power,
            manual_slots=manual_slots,
        )

    def with_es_status_response(
        self, response: Mapping[str, object]
    ) -> MarstekDeviceStatus:
        """Return status updated with an ES.GetStatus response."""
        battery_soc = _response_number(response, "bat_soc", self.battery_soc)
        ongrid_power = _response_number(response, "ongrid_power", self.ongrid_power)
        offgrid_power = _response_number(response, "offgrid_power", self.offgrid_power)
        reported_bat_power = _response_number(response, "bat_power", None)
        bat_power = (
            reported_bat_power if reported_bat_power is not None else self.bat_power
        )
        battery_capacity = _response_number(response, "bat_cap", self.battery_capacity)
        pv_power = _response_number(response, "pv_power", self.pv_power)
        # These are lifetime totals and never reset, so a lower reading is a
        # device glitch (see hold_glitches). The reply scale is per field; see
        # FIELD_UNITS for where each one comes from.
        total_pv_energy = _response_field_number(
            response, "total_pv_energy", self.total_pv_energy
        )
        total_grid_output_energy = _response_field_number(
            response, "total_grid_output_energy", self.total_grid_output_energy
        )
        total_grid_input_energy = _response_field_number(
            response, "total_grid_input_energy", self.total_grid_input_energy
        )
        total_load_energy = _response_field_number(
            response, "total_load_energy", self.total_load_energy
        )
        battery_status = self.battery_status
        if bat_power is not None:
            # The dedicated battery reading carries direction, so it is the
            # primary source for the status. Positive means charging, negative
            # means discharging; a zero reading is idle. Holding the previous
            # reading when a reply omits the field keeps the direction stable
            # instead of flipping to the grid convention for one poll.
            if bat_power > 0:
                battery_status = "charging"
            elif bat_power < 0:
                battery_status = "selling"
            else:
                battery_status = "idle"
        elif "ongrid_power" in response:
            # Older devices only report grid-tied power; derive the direction
            # from its sign as before.
            if ongrid_power is None:
                battery_status = None
            elif ongrid_power > 0:
                battery_status = "selling"
            elif ongrid_power < 0:
                battery_status = "charging"
            else:
                battery_status = "idle"

        # Prefer the dedicated battery power reading; the older devices only
        # report the grid-tied power, from which battery power is derived.
        # The reported magnitude is direction-agnostic (see battery_status).
        if bat_power is not None:
            battery_power = abs(bat_power)
        elif ongrid_power is not None:
            battery_power = abs(ongrid_power)
        else:
            battery_power = self.battery_power

        return replace(
            self,
            battery_soc=battery_soc,
            battery_power=battery_power,
            bat_power=bat_power,
            battery_status=battery_status,
            ongrid_power=ongrid_power,
            offgrid_power=offgrid_power,
            battery_capacity=battery_capacity,
            pv_power=pv_power,
            total_pv_energy=total_pv_energy,
            total_grid_output_energy=total_grid_output_energy,
            total_grid_input_energy=total_grid_input_energy,
            total_load_energy=total_load_energy,
        )

    def with_pv_status_response(
        self, response: Mapping[str, object]
    ) -> MarstekDeviceStatus:
        """Return status updated with a PV.GetStatus response."""
        values: dict[str, MarstekStatusValue | None] = {}
        for channel in range(1, 5):
            for metric in ("power", "voltage", "current"):
                key = f"pv{channel}_{metric}"
                values[key] = _response_number(response, key, getattr(self, key))
            key = f"pv{channel}_state"
            values[key] = _response_pv_state(response, key, getattr(self, key))

        return replace(self, **values)

    def with_battery_status_response(
        self, response: Mapping[str, object]
    ) -> MarstekDeviceStatus:
        """Return status updated with a Bat.GetStatus response."""
        battery_soc = _response_number(response, "soc", self.battery_soc)
        battery_temperature = _response_number(
            response, "bat_temp", self.battery_temperature
        )
        battery_remaining_capacity = _response_number(
            response, "bat_capacity", self.battery_remaining_capacity
        )
        battery_rated_capacity = _response_number(
            response, "rated_capacity", self.battery_rated_capacity
        )
        battery_soh = _response_number(response, "bat_soh", self.battery_soh)
        # The battery totals are 0.1 kWh and the backup totals 0.001 kWh; see
        # FIELD_UNITS.
        battery_total_input_energy = _response_field_number(
            response, "battery_total_input_energy", self.battery_total_input_energy
        )
        battery_total_output_energy = _response_field_number(
            response, "battery_total_output_energy", self.battery_total_output_energy
        )
        backup_input_energy = _response_field_number(
            response, "backup_input_energy", self.backup_input_energy
        )
        backup_output_energy = _response_field_number(
            response, "backup_output_energy", self.backup_output_energy
        )
        charge_permission = _response_bool(
            response, "charg_flag", self.charge_permission
        )
        discharge_permission = _response_bool(
            response, "dischrg_flag", self.discharge_permission
        )

        return replace(
            self,
            battery_soc=battery_soc,
            battery_temperature=battery_temperature,
            battery_remaining_capacity=battery_remaining_capacity,
            battery_rated_capacity=battery_rated_capacity,
            battery_soh=battery_soh,
            battery_total_input_energy=battery_total_input_energy,
            battery_total_output_energy=battery_total_output_energy,
            backup_input_energy=backup_input_energy,
            backup_output_energy=backup_output_energy,
            charge_permission=charge_permission,
            discharge_permission=discharge_permission,
        )

    def with_sys_info_response(
        self, response: Mapping[str, object]
    ) -> MarstekDeviceStatus:
        """Return status updated with a Sys.GetInfo response.

        Besides the discharge depth, the reply mirrors the settings the write
        commands expose -- the Bluetooth lock (``ble_adv_en``) and the
        front-panel LED (``led_state``) -- so those controls can report the
        value the device actually holds instead of staying write-only. The
        firmware versions are kept as reported and not normalized.

        ``ble_adv_en`` is read as "Bluetooth advertising is enabled"
        (1: on, 0: off), matching the field name and the polarity
        ``set_ble_adv(True)`` sends (1). The Open API's ``(Bluetooth lock)
        enabled`` annotation for the same field describes the lock, which has
        the opposite sense, so this is the one polarity worth confirming
        against real hardware: if toggling the control on makes the device
        report 0, the flag is inverted.
        """
        return replace(
            self,
            dod=_response_number(response, "dod", self.dod),
            bluetooth_advertising=_response_bool(
                response, "ble_adv_en", self.bluetooth_advertising
            ),
            led=_response_bool(response, "led_state", self.led),
            power_version_code=_response_number(
                response, "set_ver", self.power_version_code
            ),
            max_charge_power=_response_number(
                response, "max_charge_power", self.max_charge_power
            ),
            ems_version=_response_number(response, "ems_app_ver", self.ems_version),
            boot_version=_response_number(response, "boot_ver", self.boot_version),
            bms_version=_response_number(response, "bms_ver", self.bms_version),
            inverter_version=_response_number(
                response, "inv_ver", self.inverter_version
            ),
        )

    @property
    def power_version(self) -> int | None:
        """Return the power version in watts, mapped from the firmware code.

        ``Set.Ver`` takes the watt figure while ``Sys.GetInfo`` reports a code
        (0: 2500 W, 1: 800 W, 3: 2200 W, 5: 1500 W). A code the Open API does
        not document maps to None rather than to a guessed figure.
        """
        if self.power_version_code is None:
            return None
        return POWER_VERSION_CODES.get(int(self.power_version_code))

    def with_error_response(
        self, response: Mapping[str, object]
    ) -> MarstekDeviceStatus:
        """Return status updated with an Err.Get response.

        The firmware reports each subsystem's bitmask as a hexadecimal
        *string* (``"0x800"``), not the number the Open API documents, so the
        values are parsed base 16 and kept as integers for comparison.
        """
        return replace(
            self,
            ems_error=_response_hex(response, "EMS_ERR", self.ems_error),
            bms_error=_response_hex(response, "BMS_ERR", self.bms_error),
            inv_error=_response_hex(response, "INV_ERR", self.inv_error),
            mppt_error=_response_hex(response, "MPPT_ERR", self.mppt_error),
        )

    def with_energy_response(
        self, response: Mapping[str, object]
    ) -> MarstekDeviceStatus:
        """Return status updated with an Energy.GetData response.

        The counters are documented in 0.01 kWh and normalized to Wh here (see
        FIELD_UNITS), so they share a unit with the lifetime energy sensors fed
        by ES.GetStatus. Note they are grid-side energy, not battery throughput:
        ``total_charge`` equals ``ES.GetStatus.total_grid_input_energy / 10``
        for the same device and instant. Battery-side totals come from
        ``with_battery_status_response``.
        """
        return replace(
            self,
            energy_day_charge=_response_field_number(
                response, "energy_day_charge", self.energy_day_charge
            ),
            energy_day_discharge=_response_field_number(
                response, "energy_day_discharge", self.energy_day_discharge
            ),
            energy_month_charge=_response_field_number(
                response, "energy_month_charge", self.energy_month_charge
            ),
            energy_month_discharge=_response_field_number(
                response, "energy_month_discharge", self.energy_month_discharge
            ),
            energy_total_charge=_response_field_number(
                response, "energy_total_charge", self.energy_total_charge
            ),
            energy_total_discharge=_response_field_number(
                response, "energy_total_discharge", self.energy_total_discharge
            ),
        )

    def with_wifi_status_response(
        self, response: Mapping[str, object]
    ) -> MarstekDeviceStatus:
        """Return status updated with a Wifi.GetStatus response."""
        return replace(
            self,
            wifi_ssid=_response_str(response, "ssid", self.wifi_ssid),
            wifi_rssi=_response_number(response, "rssi", self.wifi_rssi),
            wifi_ip=_response_str(response, "sta_ip", self.wifi_ip),
            wifi_gateway=_response_str(response, "sta_gate", self.wifi_gateway),
            wifi_netmask=_response_str(response, "sta_mask", self.wifi_netmask),
            wifi_dns=_response_str(response, "sta_dns", self.wifi_dns),
        )

    def with_ble_status_response(
        self, response: Mapping[str, object]
    ) -> MarstekDeviceStatus:
        """Return status updated with a BLE.GetStatus response."""
        return replace(
            self,
            ble_state=_response_str(response, "state", self.ble_state),
        )

    def with_em_status_response(
        self, response: Mapping[str, object]
    ) -> MarstekDeviceStatus:
        """Return status updated with an EM.GetStatus response.

        The energy meter is the only source of the CT fields. ES.GetMode
        repeats them, but only in Auto and AI mode, so its copy is ignored
        (see :meth:`with_es_mode_response`) and a missing EM field simply
        keeps the previous EM reading.
        """
        ct_state = _response_ct_state(response, "ct_state", self.ct_state)
        a_power = _response_number(response, "a_power", self.a_power)
        b_power = _response_number(response, "b_power", self.b_power)
        c_power = _response_number(response, "c_power", self.c_power)
        total_power = _response_number(response, "total_power", self.total_power)
        ct_input_energy = _response_field_number(
            response, "ct_input_energy", self.ct_input_energy
        )
        ct_output_energy = _response_field_number(
            response, "ct_output_energy", self.ct_output_energy
        )

        return replace(
            self,
            ct_state=ct_state,
            a_power=a_power,
            b_power=b_power,
            c_power=c_power,
            total_power=total_power,
            ct_input_energy=ct_input_energy,
            ct_output_energy=ct_output_energy,
        )

    def has_value(self, key: str) -> bool:
        """Return whether a status field has a value."""
        return self.get_value(key) is not None

    def get_value(self, key: str) -> MarstekStatusValue | None:
        """Return a normalized status value."""
        return getattr(self, key)


def hold_glitches(
    previous: MarstekDeviceStatus | None,
    current: MarstekDeviceStatus,
    zero_soc_polls: int = 0,
    falling_energy_polls: int | Mapping[str, int] = 0,
) -> MarstekDeviceStatus:
    """Keep previous values where the firmware reports implausible readings.

    The firmware occasionally reports a battery level of 0 % right after a
    reading of 10 % or more, and a lifetime counter below its previous
    reading. Such readings are held at their previous value, so a single bad
    reply shows up neither as a spike nor as a phantom meter reset. Both are
    accepted as real once they repeat over several polls; the caller counts
    those polls and passes the counts as ``zero_soc_polls`` and
    ``falling_energy_polls``. Counter polls are tracked per counter, so one
    counter resetting does not let another's drop through. A missing value
    (``None``) is held at the last reading but does not count as a drop.
    """
    if previous is None:
        return current
    per_key = (
        falling_energy_polls if isinstance(falling_energy_polls, Mapping) else None
    )
    held: dict[str, MarstekStatusValue | None] = {}
    for key in MONOTONIC_KEYS:
        old, new = getattr(previous, key), getattr(current, key)
        if old is None:
            continue
        if new is None:
            held[key] = old
            continue
        if new < old:
            polls = per_key.get(key, 0) if per_key is not None else falling_energy_polls
            if polls < FALLING_ENERGY_POLLS:
                held[key] = old
    if (
        current.battery_soc == 0
        and (previous.battery_soc or 0) >= SOC_GLITCH_FLOOR
        and zero_soc_polls < ZERO_SOC_POLLS
    ):
        held["battery_soc"] = previous.battery_soc
    if held:
        return replace(current, **held)
    return current


def normalize_ip_address(value: str) -> str:
    """Return a canonical IPv4 literal for a possibly zero-padded address.

    Some firmware builds format their own address with two-digit octets over
    Ethernet (``192.168.03.60``). That is the same host as ``192.168.3.60``
    but not the same string: musl libc refuses to resolve the padded form and
    a string comparison against the reply's source address never matches.
    Canonicalizing at the model and socket boundaries keeps both consistent.

    Hostnames and anything that is not a dotted-quad are returned unchanged.
    """
    candidate = value.strip()
    octets = candidate.split(".")
    if len(octets) != 4 or not all(
        part.isascii() and part.isdigit() for part in octets
    ):
        return candidate
    # int() without a base treats "03" as decimal; the device means decimal
    # too. Parsing as octal ("03" -> 3, "010" -> 8) would silently change the
    # address.
    try:
        return str(IPv4Address(".".join(str(int(part)) for part in octets)))
    except ValueError:
        return candidate


def _string_value(value: object, default: str = "") -> str:
    """Return value as a string, or a default for missing values."""
    if value is None:
        return default
    value = str(value)
    return value or default


def _version_value(value: object) -> MarstekDeviceVersion:
    """Return a display-safe firmware version value."""
    return value if isinstance(value, int | str) and value != "" else 0


def _response_number(
    response: Mapping[str, object], key: str, previous_value: MarstekStatusNumber | None
) -> MarstekStatusNumber | None:
    """Return a numeric response field or its previous value when absent.

    Non-finite floats (NaN, Infinity) are rejected: Python's JSON parser
    accepts them by default, but they cannot represent a real sensor
    reading and would also bypass the monotonic-counter glitch checks.
    """
    if key not in response:
        return previous_value

    value = response[key]
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise TypeError(f"{key} must be a number or null")
    if isinstance(value, float) and not math.isfinite(value):
        raise ValueError(f"{key} must be a finite number, got {value!r}")
    return value


def _response_scaled_number(
    response: Mapping[str, object],
    key: str,
    previous_value: MarstekStatusNumber | None,
    scale: int | float,
) -> MarstekStatusNumber | None:
    """Return a numeric response field converted to its normalized unit."""
    if key not in response:
        return previous_value
    value = _response_number(response, key, None)
    return value * scale if value is not None else None


def _response_field_number(
    response: Mapping[str, object],
    field: str,
    previous_value: MarstekStatusNumber | None,
) -> MarstekStatusNumber | None:
    """Return a status field parsed with its documented reply scale.

    The scale (and the reply property name, which differs for some fields) is
    looked up in FIELD_UNITS, so the uneven 0.01 kWh / 0.1 kWh / 0.1 Wh / Wh
    scales live in exactly one place.
    """
    unit = FIELD_UNITS[field]
    return _response_scaled_number(
        response, unit.api_field, previous_value, unit.factor
    )


def _response_hex(
    response: Mapping[str, object], key: str, previous_value: int | None
) -> int | None:
    """Return a hexadecimal-string response field as an integer bitmask.

    ``Err.Get`` replies with strings such as ``"0x800"`` despite the Open API
    documenting numbers, so every string is read base 16 (the ``0x`` prefix is
    optional). A real number is accepted as-is, so firmware that follows the
    documented form keeps working.
    """
    if key not in response:
        return previous_value

    value = response[key]
    if value is None:
        return None
    if isinstance(value, bool):
        raise TypeError(f"{key} must be a hexadecimal string or a number")
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        try:
            return int(value.strip(), 16)
        except ValueError as err:
            raise ValueError(
                f"{key} must be a hexadecimal string, got {value!r}"
            ) from err
    raise TypeError(f"{key} must be a hexadecimal string or a number")


def _response_bool(
    response: Mapping[str, object], key: str, previous_value: bool | None
) -> bool | None:
    """Return a boolean response field or its previous value when absent."""
    if key not in response:
        return previous_value

    value = response[key]
    if value is None:
        return None
    if isinstance(value, bool):
        return value
    if isinstance(value, int) and value in (0, 1):
        return bool(value)
    if isinstance(value, str) and value.lower() in ("true", "false"):
        return value.lower() == "true"
    raise TypeError(f"{key} must be a boolean, 0, 1, or null")


def _response_ct_state(
    response: Mapping[str, object], key: str, previous_value: bool | None
) -> bool | None:
    """Return a CT connection state field (0: off, 1: connected)."""
    if key not in response:
        return previous_value

    value = response[key]
    if value is None:
        return None
    if isinstance(value, bool):
        return value
    if isinstance(value, int) and not isinstance(value, bool) and value in (0, 1):
        return bool(value)
    raise TypeError(f"{key} must be 0, 1, or null")


def _response_str(
    response: Mapping[str, object], key: str, previous_value: str | None
) -> str | None:
    """Return a string response field or its previous value when absent."""
    if key not in response:
        return previous_value

    value = response[key]
    if value is None:
        return None
    if isinstance(value, str):
        return value
    raise TypeError(f"{key} must be a string or null")


def _response_mode(
    response: Mapping[str, object], key: str, previous_value: str | None
) -> str | None:
    """Return a normalized operating mode response field."""
    if key not in response:
        return previous_value

    value = response[key]
    if value is None:
        return None
    if isinstance(value, str):
        normalized = value.casefold()
        if normalized in _DEVICE_MODE_MAP.values():
            return normalized
    elif (
        isinstance(value, int)
        and not isinstance(value, bool)
        and (normalized := _DEVICE_MODE_MAP.get(value))
    ):
        return normalized
    raise TypeError(f"{key} must be a supported operating mode or null")


def _response_pv_state(
    response: Mapping[str, object], key: str, previous_value: str | None
) -> str | None:
    """Return a normalized PV state response field."""
    if key not in response:
        return previous_value

    value = response[key]
    if value is None:
        return None
    if (
        isinstance(value, int)
        and not isinstance(value, bool)
        and (normalized := _PV_STATE_MAP.get(value))
    ):
        return normalized
    raise TypeError(f"{key} must be 0, 1, or null")
