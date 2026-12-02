"""Tests for the per-device method-support tracking."""

from __future__ import annotations

import json
from typing import Any

import pytest

from aiomarstek import (
    CMD_DOD_SET,
    CMD_SYS_REBOOT,
    CMD_TIME_GET,
    MarstekMethodNotSupported,
    MarstekUDPClient,
)

DEVICE_IP = "192.168.1.10"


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
