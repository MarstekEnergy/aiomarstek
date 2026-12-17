"""Tests for the public constants."""

from __future__ import annotations

from aiomarstek import const


def test_default_udp_port() -> None:
    """Marstek devices listen on UDP port 30000."""
    assert const.DEFAULT_UDP_PORT == 30000


def test_discovery_timeout() -> None:
    """Discovery waits ten seconds for responses."""
    assert const.DISCOVERY_TIMEOUT == 10.0


def test_command_methods() -> None:
    """Command method strings match the device protocol."""
    assert const.CMD_DISCOVER == "Marstek.GetDevice"
    assert const.CMD_BATTERY_STATUS == "Bat.GetStatus"
    assert const.CMD_ES_STATUS == "ES.GetStatus"
    assert const.CMD_ES_MODE == "ES.GetMode"
    assert const.CMD_PV_GET_STATUS == "PV.GetStatus"


def test_venusc_is_not_supported() -> None:
    """Venus C is excluded until confirmed on real hardware."""
    for excluded in (
        "VenusC",
        "Venus C",
    ):
        assert excluded not in const.SUPPORTED_DEVICE_TYPES, (
            f"{excluded} must not be in the supported set yet"
        )
    # The supported set covers Venus E / A / D / E mini.
    assert "VNSE3-0" in const.SUPPORTED_DEVICE_TYPES
    assert "VNSA-0" in const.SUPPORTED_DEVICE_TYPES
    assert "VNSD-0" in const.SUPPORTED_DEVICE_TYPES
    assert "VNSEM-0" in const.SUPPORTED_DEVICE_TYPES
    assert "VNSEMINI-0" in const.SUPPORTED_DEVICE_TYPES
    assert "VenusEmini" in const.SUPPORTED_DEVICE_TYPES
    assert "Venus E mini" in const.SUPPORTED_DEVICE_TYPES


def test_power_versions_for_venus_a() -> None:
    """Venus A exposes the documented 800/1200/1500 W versions."""
    versions = const.power_versions_for("VNSA-0")
    assert versions == (800, 1200, 1500)
    assert const.power_versions_for("VenusA") == (800, 1200, 1500)


def test_power_versions_for_venus_d() -> None:
    """Venus D exposes the documented 800/2200 W versions."""
    assert const.power_versions_for("VNSD-0") == (800, 2200)


def test_power_versions_for_venus_e() -> None:
    """Venus E exposes the documented 800/2500 W versions."""
    assert const.power_versions_for("VNSE3-0") == (800, 2500)


def test_power_versions_for_venus_e_mini() -> None:
    """Venus E mini exposes the 800 W baseline and 1500 W premium tier."""
    assert const.power_versions_for("VNSEM-0") == (800, 1500)
    assert const.power_versions_for("VNSEMINI-0") == (800, 1500)
    assert const.power_versions_for("VenusEmini") == (800, 1500)
    assert const.power_versions_for("Venus E mini") == (800, 1500)


def test_power_versions_for_unknown_model_falls_back() -> None:
    """Unknown models get the full option set rather than an empty tuple."""
    versions = const.power_versions_for("UnknownModel")
    assert versions == const.POWER_VERSIONS


def test_max_charge_power_options_are_fixed() -> None:
    """Set.MaxChargePower offers the same two caps on every model."""
    assert const.MAX_CHARGE_POWER_OPTIONS == (800, 2500)
