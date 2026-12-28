"""Tests for the per-device method-support tracking."""

from __future__ import annotations

import json
import logging
from datetime import datetime
from typing import Any

import pytest

from aiomarstek import (
    CMD_BATTERY_STATUS,
    CMD_DOD_SET,
    CMD_FACTORY_RESET,
    CMD_SYS_REBOOT,
    CMD_TIME_GET,
    CMD_TIME_SET,
    MarstekMethodNotSupported,
    MarstekSetError,
    MarstekTimeError,
    MarstekUDPClient,
)
from aiomarstek.const import METHOD_REJECTION_THRESHOLD

DEVICE_IP = "192.168.1.10"
OTHER_IP = "192.168.1.11"
ANSWER = {"result": {"soc": 90}}
REJECTION = {"error": {"code": -32601, "message": "Method not found"}}
TIME_ANSWER = {
    "result": {
        "id": 0,
        "year": 2026,
        "month": 12,
        "day": 2,
        "hour": 12,
        "minute": 30,
        "second": 45,
    }
}


class _Replies:
    """Serve a scripted list of replies and record the messages sent."""

    def __init__(self, *responses: dict[str, Any] | Exception) -> None:
        self.responses = list(responses)
        self.messages: list[dict[str, Any]] = []

    def _next(self, message: str) -> dict[str, Any]:
        self.messages.append(json.loads(message))
        response = self.responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return response

    async def send_request(
        self, message: str, *_args: Any, **_kwargs: Any
    ) -> dict[str, Any]:
        return self._next(message)

    async def send_request_with_polling_control(
        self, message: str, *_args: Any, **_kwargs: Any
    ) -> dict[str, Any]:
        return self._next(message)


def _client(replies: _Replies) -> MarstekUDPClient:
    client = MarstekUDPClient()
    client.send_request = replies.send_request  # type: ignore[method-assign]
    client.send_request_with_polling_control = (  # type: ignore[method-assign]
        replies.send_request_with_polling_control
    )
    return client


async def _query(client: MarstekUDPClient, device_ip: str = DEVICE_IP) -> None:
    """Ask one device for its battery status, using its next scripted reply."""
    await client._async_query_component(
        "{}", device_ip, CMD_BATTERY_STATUS, timeout=1.0
    )


async def test_status_query_with_method_not_found_is_recorded() -> None:
    """A -32601 reply marks the method, and the set reports it."""
    client = _client(_Replies({"error": {"code": -32601}}))

    assert (
        await client._async_query_component("{}", DEVICE_IP, "Sys.GetInfo", timeout=1.0)
        is None
    )
    assert client.unsupported_methods(DEVICE_IP) == frozenset({"Sys.GetInfo"})


@pytest.mark.parametrize("status_code", [424, 425])
async def test_custom_status_codes_also_mark_the_method(status_code: int) -> None:
    """Rev 4.0 reports a missing method as 424/425 in error.data."""
    client = _client(_Replies({"error": {"code": -32603, "data": status_code}}))

    await client._async_query_component("{}", DEVICE_IP, "Err.Get", timeout=1.0)

    assert client.unsupported_methods(DEVICE_IP) == frozenset({"Err.Get"})


async def test_invalid_params_is_not_a_capability_verdict() -> None:
    """-32602/426 means our parameter is wrong, not that the method is missing."""
    client = _client(_Replies({"error": {"code": -32602, "data": 426}}))

    await client._async_query_component("{}", DEVICE_IP, "Time.Get", timeout=1.0)

    assert client.unsupported_methods(DEVICE_IP) == frozenset()


async def test_silence_is_not_a_capability_verdict() -> None:
    """A timeout says nothing about whether the firmware knows the method."""
    client = _client(_Replies(TimeoutError()))

    assert (
        await client._async_query_component(
            "{}", DEVICE_IP, "Energy.GetData", timeout=1.0
        )
        is None
    )
    assert client.unsupported_methods(DEVICE_IP) == frozenset()


async def test_write_method_not_found_is_recorded_and_raised() -> None:
    """A vanished write method still raises, and is remembered."""
    client = _client(_Replies({"error": {"code": -32601}}))

    with pytest.raises(MarstekMethodNotSupported):
        await client.set_dod(DEVICE_IP, 60)

    assert client.unsupported_methods(DEVICE_IP) == frozenset({CMD_DOD_SET})


async def test_reboot_method_not_found_is_recorded_and_raised() -> None:
    """Sys.Reboot missing is reported as "not supported", not as a rejection."""
    client = _client(_Replies({"error": {"code": -32601}}))

    with pytest.raises(MarstekMethodNotSupported):
        await client.reboot(DEVICE_IP)

    assert client.unsupported_methods(DEVICE_IP) == frozenset({CMD_SYS_REBOOT})


async def test_time_get_method_not_found_is_recorded_and_raised() -> None:
    """The clock read feeds the same set as the other optional methods."""
    client = _client(_Replies({"error": {"code": -32601}}))

    with pytest.raises(MarstekMethodNotSupported):
        await client.get_device_time(DEVICE_IP)

    assert client.unsupported_methods(DEVICE_IP) == frozenset({CMD_TIME_GET})


async def test_clear_unsupported_methods_forgets_the_verdicts() -> None:
    """A firmware change drops the old verdicts so the methods are asked again."""
    client = _client(_Replies({"error": {"code": -32601}}))
    await client._async_query_component("{}", DEVICE_IP, "Sys.GetInfo", timeout=1.0)
    assert client.unsupported_methods(DEVICE_IP) == frozenset({"Sys.GetInfo"})

    client.clear_unsupported_methods(DEVICE_IP)

    assert client.unsupported_methods(DEVICE_IP) == frozenset()
    # Another device's verdicts are not touched by one clear.
    client._mark_method_unsupported("192.168.1.11", "Err.Get")
    client.clear_unsupported_methods(DEVICE_IP)
    assert client.unsupported_methods("192.168.1.11") == frozenset({"Err.Get"})


def test_clear_unsupported_methods_is_a_no_op_without_verdicts() -> None:
    """Clearing a device that never rejected anything is safe."""
    client = MarstekUDPClient()

    client.clear_unsupported_methods(DEVICE_IP)

    assert client.unsupported_methods(DEVICE_IP) == frozenset()


async def test_clearing_reopens_the_probe_on_the_next_status_round(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The real contract: a cleared method is actually asked again.

    ``clear_unsupported_methods`` is only useful if the status round stops
    skipping the method. This drives the round itself and reads the request
    list, so it fails if the skip is keyed off anything other than the set.
    """
    client = MarstekUDPClient()
    asked: list[str] = []

    async def fake_send_request(*args: Any, **_kwargs: Any) -> dict[str, Any]:
        method = json.loads(args[0])["method"]
        asked.append(method)
        if method == "Sys.GetInfo":
            return {"error": {"code": -32601, "message": "Method not found"}}
        return {"result": {"mode": 0}}

    monkeypatch.setattr(client, "send_request", fake_send_request)

    await client.get_device_status(
        DEVICE_IP, delay_ms=0, include_pv=False, force_extras=True
    )
    assert "Sys.GetInfo" in asked
    assert client.unsupported_methods(DEVICE_IP) == frozenset({"Sys.GetInfo"})

    asked.clear()
    await client.get_device_status(
        DEVICE_IP, delay_ms=0, include_pv=False, force_extras=True
    )
    assert "Sys.GetInfo" not in asked, "a marked method must be skipped"

    client.clear_unsupported_methods(DEVICE_IP)
    asked.clear()
    await client.get_device_status(
        DEVICE_IP, delay_ms=0, include_pv=False, force_extras=True
    )
    assert "Sys.GetInfo" in asked, "the next round must probe it again"


async def test_stray_rejection_does_not_disable_a_method_that_answered(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """One "method not found" from a working method is asked again next poll."""
    client = MarstekUDPClient()
    battery = _Replies(
        {"result": {"bat_temp": 20}}, REJECTION, {"result": {"bat_temp": 25}}
    )

    async def fake_send_request(*args: Any, **_kwargs: Any) -> dict[str, Any]:
        if json.loads(args[0])["method"] == CMD_BATTERY_STATUS:
            return await battery.send_request(args[0])
        return {"result": {"mode": 0}}

    monkeypatch.setattr(client, "send_request", fake_send_request)

    temperatures = []
    for _ in range(3):
        status = await client.get_device_status(DEVICE_IP, delay_ms=0, include_pv=False)
        temperatures.append(status.battery_temperature)
        assert client.unsupported_methods(DEVICE_IP) == frozenset()

    assert len(battery.messages) == 3
    assert temperatures == [20, 20, 25]


async def test_repeated_rejections_mark_a_method_that_answered() -> None:
    """A method that keeps being rejected is reported as unsupported."""
    client = _client(_Replies(ANSWER, *[REJECTION] * METHOD_REJECTION_THRESHOLD))
    await _query(client)

    for _ in range(METHOD_REJECTION_THRESHOLD - 1):
        await _query(client)
        assert client.unsupported_methods(DEVICE_IP) == frozenset()

    await _query(client)
    assert client.unsupported_methods(DEVICE_IP) == frozenset({CMD_BATTERY_STATUS})


async def test_an_answer_restarts_the_rejection_count() -> None:
    """Only rejections in a row count against a method."""
    almost = [REJECTION] * (METHOD_REJECTION_THRESHOLD - 1)
    replies = _Replies(ANSWER, *almost, ANSWER, *almost)
    client = _client(replies)

    while replies.responses:
        await _query(client)

    assert client.unsupported_methods(DEVICE_IP) == frozenset()


async def test_silence_does_not_restart_the_rejection_count() -> None:
    """A timeout between rejections is neither an answer nor a rejection."""
    replies = _Replies(ANSWER, REJECTION, TimeoutError(), REJECTION, REJECTION)
    client = _client(replies)

    while replies.responses:
        await _query(client)

    assert client.unsupported_methods(DEVICE_IP) == frozenset({CMD_BATTERY_STATUS})


async def test_clear_also_forgets_that_a_method_answered() -> None:
    """After a clear the first rejection rules the method out again."""
    client = _client(_Replies(ANSWER, REJECTION))
    await _query(client)

    client.clear_unsupported_methods(DEVICE_IP)
    await _query(client)

    assert client.unsupported_methods(DEVICE_IP) == frozenset({CMD_BATTERY_STATUS})


async def test_rejection_counts_are_per_device() -> None:
    """One device's answer does not protect the method on another."""
    client = _client(_Replies(ANSWER, REJECTION, REJECTION))
    await _query(client)

    await _query(client, OTHER_IP)
    await _query(client)

    assert client.unsupported_methods(OTHER_IP) == frozenset({CMD_BATTERY_STATUS})
    assert client.unsupported_methods(DEVICE_IP) == frozenset()


async def test_write_that_worked_before_is_not_listed_after_one_rejection() -> None:
    """One rejection fails that write as a normal error, not a capability verdict."""
    client = _client(_Replies({"result": {"set_result": True}}, REJECTION))
    await client.set_dod(DEVICE_IP, 60)

    with pytest.raises(MarstekSetError):
        await client.set_dod(DEVICE_IP, 60)

    assert client.unsupported_methods(DEVICE_IP) == frozenset()


async def test_repeated_write_rejections_mark_the_method() -> None:
    """A write method rejected repeatedly is reported as unsupported."""
    client = _client(
        _Replies(
            {"result": {"set_result": True}},
            *[REJECTION] * METHOD_REJECTION_THRESHOLD,
        )
    )
    await client.set_dod(DEVICE_IP, 60)

    for _ in range(METHOD_REJECTION_THRESHOLD - 1):
        with pytest.raises(MarstekSetError):
            await client.set_dod(DEVICE_IP, 60)
        assert client.unsupported_methods(DEVICE_IP) == frozenset()

    with pytest.raises(MarstekMethodNotSupported):
        await client.set_dod(DEVICE_IP, 60)
    assert client.unsupported_methods(DEVICE_IP) == frozenset({CMD_DOD_SET})


async def test_time_get_that_answered_before_needs_repeated_rejections() -> None:
    """A single rejection of a working Time.Get is not a capability verdict."""
    client = _client(_Replies(TIME_ANSWER, *[REJECTION] * METHOD_REJECTION_THRESHOLD))
    await client.get_device_time(DEVICE_IP)

    for _ in range(METHOD_REJECTION_THRESHOLD - 1):
        with pytest.raises(MarstekTimeError):
            await client.get_device_time(DEVICE_IP)
        assert client.unsupported_methods(DEVICE_IP) == frozenset()

    with pytest.raises(MarstekMethodNotSupported):
        await client.get_device_time(DEVICE_IP)
    assert client.unsupported_methods(DEVICE_IP) == frozenset({CMD_TIME_GET})


async def test_time_set_that_worked_before_needs_repeated_rejections() -> None:
    """A single rejection of a working Time.Set is a set error, not a verdict."""
    client = _client(
        _Replies(
            {"result": {"set_result": True}},
            *[REJECTION] * METHOD_REJECTION_THRESHOLD,
        )
    )
    moment = datetime(2026, 12, 2, 12, 30, 45)
    await client.set_device_time(DEVICE_IP, moment)

    for _ in range(METHOD_REJECTION_THRESHOLD - 1):
        with pytest.raises(MarstekSetError):
            await client.set_device_time(DEVICE_IP, moment)
        assert client.unsupported_methods(DEVICE_IP) == frozenset()

    with pytest.raises(MarstekMethodNotSupported):
        await client.set_device_time(DEVICE_IP, moment)
    assert client.unsupported_methods(DEVICE_IP) == frozenset({CMD_TIME_SET})


async def test_factory_reset_missing_method_is_recorded_and_raised() -> None:
    """A firmware without Reset.Factory is reported as not supported."""
    client = _client(_Replies(REJECTION))

    with pytest.raises(MarstekMethodNotSupported):
        await client.factory_reset(DEVICE_IP)

    assert client.unsupported_methods(DEVICE_IP) == frozenset({CMD_FACTORY_RESET})


async def test_factory_reset_that_worked_before_needs_repeated_rejections() -> None:
    """A single rejection of a working Reset.Factory is a set error, not a verdict."""
    client = _client(
        _Replies(
            {"result": {"set_result": True}},
            *[REJECTION] * METHOD_REJECTION_THRESHOLD,
        )
    )
    await client.factory_reset(DEVICE_IP)

    for _ in range(METHOD_REJECTION_THRESHOLD - 1):
        with pytest.raises(MarstekSetError):
            await client.factory_reset(DEVICE_IP)
        assert client.unsupported_methods(DEVICE_IP) == frozenset()

    with pytest.raises(MarstekMethodNotSupported):
        await client.factory_reset(DEVICE_IP)
    assert client.unsupported_methods(DEVICE_IP) == frozenset({CMD_FACTORY_RESET})


async def test_reboot_that_worked_before_needs_repeated_rejections() -> None:
    """A single rejection of a working Sys.Reboot is a set error, not a verdict."""
    client = _client(
        _Replies(
            {"result": {"set_result": True}},
            *[REJECTION] * METHOD_REJECTION_THRESHOLD,
        )
    )
    await client.reboot(DEVICE_IP)

    for _ in range(METHOD_REJECTION_THRESHOLD - 1):
        with pytest.raises(MarstekSetError):
            await client.reboot(DEVICE_IP)
        assert client.unsupported_methods(DEVICE_IP) == frozenset()

    with pytest.raises(MarstekMethodNotSupported):
        await client.reboot(DEVICE_IP)
    assert client.unsupported_methods(DEVICE_IP) == frozenset({CMD_SYS_REBOOT})


async def test_rejection_log_records_the_device_error_code(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """The debug log keeps the raw error code/data for diagnosis."""
    client = _client(_Replies(ANSWER, {"error": {"code": -32603, "data": 425}}))
    await _query(client)

    with caplog.at_level(logging.DEBUG, logger="aiomarstek.udp_client"):
        await _query(client)

    assert "error code -32603, data 425" in caplog.text


async def test_unsupported_log_records_the_device_error_code(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """The final verdict log keeps the raw error code/data too."""
    client = _client(_Replies({"error": {"code": -32603, "data": 425}}))

    with caplog.at_level(logging.DEBUG, logger="aiomarstek.udp_client"):
        await _query(client)

    assert "error code -32603, data 425" in caplog.text


async def test_method_recovers_after_a_run_of_rejections(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A method that once answered stays polled while listed, and is unlisted."""
    client = MarstekUDPClient()
    battery = _Replies(
        {"result": {"bat_temp": 20}},
        *[REJECTION] * METHOD_REJECTION_THRESHOLD,
        {"result": {"bat_temp": 25}},
    )

    async def fake_send_request(*args: Any, **_kwargs: Any) -> dict[str, Any]:
        if json.loads(args[0])["method"] == CMD_BATTERY_STATUS:
            return await battery.send_request(args[0])
        return {"result": {"mode": 0}}

    monkeypatch.setattr(client, "send_request", fake_send_request)

    async def poll() -> Any:
        return await client.get_device_status(DEVICE_IP, delay_ms=0, include_pv=False)

    for _ in range(METHOD_REJECTION_THRESHOLD + 1):
        await poll()
    assert client.unsupported_methods(DEVICE_IP) == frozenset({CMD_BATTERY_STATUS})

    status = await poll()

    assert len(battery.messages) == METHOD_REJECTION_THRESHOLD + 2
    assert status.battery_temperature == 25
    assert client.unsupported_methods(DEVICE_IP) == frozenset()


async def test_never_answered_method_is_not_asked_again(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A method rejected before it ever answered is listed and left alone."""
    client = MarstekUDPClient()
    asked: list[str] = []

    async def fake_send_request(*args: Any, **_kwargs: Any) -> dict[str, Any]:
        method = json.loads(args[0])["method"]
        asked.append(method)
        if method == CMD_BATTERY_STATUS:
            return REJECTION
        return {"result": {"mode": 0}}

    monkeypatch.setattr(client, "send_request", fake_send_request)

    for _ in range(3):
        await client.get_device_status(DEVICE_IP, delay_ms=0, include_pv=False)
        assert client.unsupported_methods(DEVICE_IP) == frozenset({CMD_BATTERY_STATUS})

    assert asked.count(CMD_BATTERY_STATUS) == 1


async def test_write_accepted_later_is_no_longer_listed() -> None:
    """A write rejected first and accepted later is taken off the list."""
    client = _client(_Replies(REJECTION, {"result": {"set_result": True}}))
    with pytest.raises(MarstekMethodNotSupported):
        await client.set_dod(DEVICE_IP, 60)
    assert client.unsupported_methods(DEVICE_IP) == frozenset({CMD_DOD_SET})

    await client.set_dod(DEVICE_IP, 60)

    assert client.unsupported_methods(DEVICE_IP) == frozenset()
