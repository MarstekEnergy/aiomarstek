"""Tests for the Err.Get bit-field decoder."""

from aiomarstek import MAX_FLAGS, decode_flags


def test_zero_code_means_no_flags() -> None:
    """A code of 0 is the device's "nothing raised" value."""
    assert decode_flags("ems_error", 0) == []
    assert decode_flags("ems_error", None) == []


def test_single_bit_is_named() -> None:
    """0x800 is bit 11, the Ethernet controller fault."""
    assert decode_flags("ems_error", 0x800) == [
        "bit 11 · CH395 fault (Ethernet controller)"
    ]


def test_several_bits_are_all_listed() -> None:
    """Bit fields are not enumerations: every set bit is reported."""
    assert decode_flags("ems_error", 0b100000001) == [
        "bit 0 · BMS communication fault",
        "bit 8 · EEPROM fault",
    ]


def test_inverter_uses_64_bits() -> None:
    """Bits above 31 are real faults on the inverter code and must not be lost."""
    flags = decode_flags("inv_error", (1 << 40) | 1)
    assert flags == [
        "bit 0 · Grid overvoltage",
        "bit 40 · Backup (off-grid) power overload",
    ]


def test_undocumented_bit_is_still_reported() -> None:
    """A firmware newer than the table must not look healthy."""
    assert decode_flags("mppt_error", 0b101) == [
        "bit 0 · not documented",
        "bit 2 · not documented",
    ]


def test_long_flag_lists_are_capped() -> None:
    """The attribute is shown in a narrow tile, so the tail is summarized."""
    flags = decode_flags("bms_error", 0xFFFFFFFF)
    assert len(flags) == MAX_FLAGS + 1
    assert flags[-1] == f"+{32 - MAX_FLAGS} more set bit(s)"
