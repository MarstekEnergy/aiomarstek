"""Tests for the Time.* commands and the mode-only Manual switch."""

from __future__ import annotations

import json
from datetime import datetime
from typing import Any

import pytest

from aiomarstek import (
    MarstekMethodNotSupported,
    MarstekSetError,
    MarstekTimeError,
    MarstekUDPClient,
)

DEVICE_IP = "192.168.1.10"


class _RecordingRequests:
    """Stands in for the two request entry points and records the messages."""

    def __init__(
        self,
        read_response: dict[str, Any] | None = None,
        write_responses: list[dict[str, Any] | Exception] | None = None,
    ) -> None:
        self.read_response = read_response if read_response is not None else {}
        self.write_responses = list(write_responses or [])
        self.read_messages: list[str] = []
        self.write_messages: list[str] = []
        self.read_kwargs: list[dict[str, Any]] = []

    async def send_request(
        self, message: str, *_args: Any, **kwargs: Any
    ) -> dict[str, Any]:
        self.read_messages.append(message)
        self.read_kwargs.append(kwargs)
        return self.read_response

    async def send_request_with_polling_control(
        self, message: str, *_args: Any, **_kwargs: Any
    ) -> dict[str, Any]:
        self.write_messages.append(message)
        response = self.write_responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return response


def _client(requests: _RecordingRequests) -> MarstekUDPClient:
    client = MarstekUDPClient()
    client.send_request = requests.send_request  # type: ignore[method-assign]
    client.send_request_with_polling_control = (  # type: ignore[method-assign]
        requests.send_request_with_polling_control
    )
    return client


def _time_payload(**overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "id": 0,
        "year": 2026,
        "month": 12,
        "day": 2,
        "hour": 12,
        "minute": 30,
        "second": 45,
    }
    payload.update(overrides)
    return payload


async def test_get_device_time_parses_the_reply() -> None:
    """Time.Get is sent and its fields become a naive datetime."""
    requests = _RecordingRequests({"result": _time_payload()})
    client = _client(requests)

    moment = await client.get_device_time(DEVICE_IP, port=30000)

    assert moment == datetime(2026, 12, 2, 12, 30, 45)
    assert moment.tzinfo is None
    message = json.loads(requests.read_messages[0])
    assert message["method"] == "Time.Get"
    assert message["params"] == {"id": 0}
    assert requests.read_kwargs[0]["quiet_on_timeout"] is True


async def test_get_device_time_reports_an_old_firmware() -> None:
    """A -32601 JSON-RPC error means the method does not exist."""
    requests = _RecordingRequests({"error": {"code": -32601, "message": "not found"}})
    client = _client(requests)

    with pytest.raises(MarstekMethodNotSupported) as err:
        await client.get_device_time(DEVICE_IP)

    assert err.value.device_ip == DEVICE_IP
    assert err.value.method == "Time.Get"


@pytest.mark.parametrize(
    "response",
    [
        {"result": _time_payload(year="nope")},
        {"result": _time_payload(month=True)},
        {"result": _time_payload(month=13)},
        {"result": {"id": 0}},
        {},
    ],
)
async def test_get_device_time_rejects_an_unusable_reply(
    response: dict[str, Any],
) -> None:
    """Bad fields, an impossible date and a missing body are all bad replies."""
    client = _client(_RecordingRequests(response))

    with pytest.raises(MarstekTimeError):
        await client.get_device_time(DEVICE_IP)


async def test_set_device_time_sends_local_fields_and_accepts_ture() -> None:
    """Time.Set carries the wall-clock fields; the device may answer 'ture'."""
    requests = _RecordingRequests(write_responses=[{"result": {"set_result": "ture"}}])
    client = _client(requests)

    await client.set_device_time(DEVICE_IP, datetime(2026, 12, 2, 12, 0, 5), port=30000)

    message = json.loads(requests.write_messages[0])
    assert message["method"] == "Time.Set"
    assert message["params"] == {
        "id": 0,
        "year": 2026,
        "month": 12,
        "day": 2,
        "hour": 12,
        "minute": 0,
        "second": 5,
    }


async def test_set_device_time_retries_a_lost_datagram() -> None:
    """A silent attempt is retried like the library's other writes."""
    requests = _RecordingRequests(
        write_responses=[TimeoutError("lost"), {"result": {"set_result": True}}]
    )
    client = _client(requests)

    await client.set_device_time(DEVICE_IP, datetime(2026, 12, 2, 12, 0, 5))

    assert len(requests.write_messages) == 2


async def test_set_device_time_gives_up_after_the_retries() -> None:
    """A device that never answers becomes a MarstekSetError, not a hang."""
    requests = _RecordingRequests(write_responses=[TimeoutError("lost")] * 10)
    client = _client(requests)

    with pytest.raises(MarstekSetError):
        await client.set_device_time(DEVICE_IP, datetime(2026, 12, 2, 12, 0, 5))


async def test_set_device_time_raises_on_rejection_and_missing_result() -> None:
    """A false set_result or a reply without a body fails the write."""
    rejected = _client(
        _RecordingRequests(write_responses=[{"result": {"set_result": False}}])
    )
    with pytest.raises(MarstekSetError):
        await rejected.set_device_time(DEVICE_IP, datetime(2026, 12, 2, 12, 0, 5))

    empty = _client(_RecordingRequests(write_responses=[{}]))
    with pytest.raises(MarstekSetError):
        await empty.set_device_time(DEVICE_IP, datetime(2026, 12, 2, 12, 0, 5))


async def test_set_device_time_reports_an_old_firmware() -> None:
    """A -32601 reply to Time.Set means the firmware lacks the method."""
    client = _client(_RecordingRequests(write_responses=[{"error": {"code": -32601}}]))

    with pytest.raises(MarstekMethodNotSupported):
        await client.set_device_time(DEVICE_IP, datetime(2026, 12, 2, 12, 0, 5))


async def test_set_manual_mode_sends_only_the_mode() -> None:
    """Selecting Manual must not resend (and so rewrite) the stored schedule."""
    requests = _RecordingRequests(write_responses=[{"result": {"set_result": True}}])
    client = _client(requests)

    await client.set_manual_mode(DEVICE_IP, port=30000)

    message = json.loads(requests.write_messages[0])
    assert message["method"] == "ES.SetMode"
    assert message["params"] == {"id": 0, "config": {"mode": "Manual"}}


async def test_set_manual_mode_reports_an_old_firmware() -> None:
    """A firmware that rejects ES.SetMode raises rather than looking done."""
    client = _client(
        _RecordingRequests(write_responses=[{"result": {"set_result": 0}}])
    )

    with pytest.raises(MarstekSetError):
        await client.set_manual_mode(DEVICE_IP)
