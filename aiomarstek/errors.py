"""Decode the bit-field fault codes reported by ``Err.Get``.

The device sends one unsigned bitmask per subsystem. Every bit carries exactly
one fault condition, so a code word can (and regularly does) hold several active
faults at once -- these are not enumerations.

Bit tables come from the vendor's fault-code document. Positions the document
lists as reserved are deliberately absent here: they are still reported by
:func:`decode_flags` as ``bit N`` so a newer firmware cannot hide a fault behind
a table that predates it.
"""

from __future__ import annotations

from typing import Final

# EMS ("central controller") fault code, 32 bit.
EMS_FLAGS: Final[dict[int, str]] = {
    0: "BMS communication fault",
    1: "MPPT communication fault",
    2: "VNS communication fault",
    3: "BMS inconsistency",
    8: "EEPROM fault",
    9: "Flash fault",
    10: "SRAM fault",
    11: "CH395 fault (Ethernet controller)",
    12: "FC41D fault (Wi-Fi module)",
    13: "LD2402 fault (24 GHz radar sensor)",
}

# BMS fault code, 32 bit.
BMS_FLAGS: Final[dict[int, str]] = {
    0: "Cell undervoltage",
    1: "Cell overvoltage",
    2: "Charge overcurrent",
    3: "Discharge overcurrent",
    4: "Charge NTC low temperature",
    5: "Charge NTC high temperature",
    6: "Discharge NTC low temperature",
    7: "Discharge NTC high temperature",
    8: "MOSFET overtemperature",
    9: "Short circuit",
    10: "Charge MOSFET failure",
    11: "Discharge MOSFET failure",
    12: "Pre-charge timeout",
    25: "NTC sensor failure",
    26: "Excessive cell voltage spread",
    27: "Cell voltage sampling fault",
    28: "Ambient NTC high temperature",
    29: "Ambient NTC low temperature",
    30: "Firmware version mismatch",
    31: "Intra-pack communication timeout",
}

# Inverter fault code ("group e1"), 64 bit. Truncating it to 32 bits would
# silently drop bits 32-63, which hold the hardware-protection faults.
INVERTER_FLAGS: Final[dict[int, str]] = {
    0: "Grid overvoltage",
    1: "Grid undervoltage",
    2: "Grid overfrequency",
    3: "Grid underfrequency",
    4: "Peak voltage abnormal",
    5: "DC current component abnormal",
    6: "DC voltage component abnormal",
    7: "Grid voltage waveform abnormal",
    8: "PLL fault",
    16: "Battery overvoltage",
    17: "Battery undervoltage",
    18: "Battery overcurrent",
    19: "Battery SOC too low",
    20: "Battery communication fault",
    21: "Other battery fault",
    32: "Hardware fault - bus overvoltage",
    33: "Hardware fault - output overcurrent",
    34: "Hardware fault - resonant tank output overcurrent",
    35: "Hardware fault - battery overcurrent",
    36: "Hardware protection (fault details not captured)",
    37: "Software output overcurrent",
    38: "HV bus overvoltage",
    39: "HV bus undervoltage",
    40: "Backup (off-grid) power overload",
    41: "State machine fault",
    42: "Overtemperature protection",
    43: "Inverter soft-start timeout",
    44: "Low-voltage side sampling fault",
    48: "EEPROM fault",
    49: "Self-test fault",
    50: "Other system fault",
}

# ``Err.Get`` also reports MPPT_ERR, but the vendor document has no table for it
# yet. An empty table makes every set bit surface as "bit N" instead of being
# swallowed.
MPPT_FLAGS: Final[dict[int, str]] = {}

ERR_FLAGS: Final[dict[str, dict[int, str]]] = {
    "ems_error": EMS_FLAGS,
    "bms_error": BMS_FLAGS,
    "inv_error": INVERTER_FLAGS,
    "mppt_error": MPPT_FLAGS,
}

# The inverter code is the only 64-bit one; the rest stop at 31.
_BIT_WIDTH: Final[dict[str, int]] = {
    "ems_error": 32,
    "bms_error": 32,
    "inv_error": 64,
    "mppt_error": 32,
}

# A pathological bitmask can set dozens of bits; the attribute is meant for a
# panel tile, not for a log dump.
MAX_FLAGS: Final = 6


def decode_flags(key: str, code: int | None) -> list[str]:
    """Return the active faults of ``code`` as ``bit n · description`` strings.

    ``code`` of 0 (or None) yields an empty list. Bits that are set but missing
    from the table are reported as ``bit n · not documented`` so a firmware
    newer than this table still shows up instead of looking healthy.
    """
    if code is None or code <= 0:
        return []

    table = ERR_FLAGS.get(key, {})
    width = _BIT_WIDTH.get(key, 32)

    active: list[str] = []
    for bit in range(width):
        if not (code >> bit) & 1:
            continue
        active.append(f"bit {bit} · {table.get(bit, 'not documented')}")
        if len(active) >= MAX_FLAGS:
            remaining = _count_remaining(code, bit + 1, width)
            if remaining:
                active.append(f"+{remaining} more set bit(s)")
            break
    return active


def _count_remaining(code: int, start: int, width: int) -> int:
    """Count set bits from ``start`` up to ``width`` (used for the tail notice)."""
    return sum(1 for bit in range(start, width) if (code >> bit) & 1)
