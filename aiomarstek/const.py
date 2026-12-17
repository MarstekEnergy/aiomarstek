"""Constants for the Marstek client library."""

from __future__ import annotations

from typing import Final

DEFAULT_UDP_PORT: Final = 30000
DISCOVERY_TIMEOUT: Final = 10.0

CMD_DISCOVER: Final = "Marstek.GetDevice"
CMD_BATTERY_STATUS: Final = "Bat.GetStatus"
CMD_ES_STATUS: Final = "ES.GetStatus"
CMD_ES_MODE: Final = "ES.GetMode"
CMD_ES_SET_MODE: Final = "ES.SetMode"
CMD_PV_GET_STATUS: Final = "PV.GetStatus"
CMD_WIFI_STATUS: Final = "Wifi.GetStatus"
CMD_BLE_STATUS: Final = "BLE.GetStatus"
CMD_EM_STATUS: Final = "EM.GetStatus"
CMD_DOD_SET: Final = "DOD.SET"
CMD_BLE_ADV: Final = "Ble.Adv"
CMD_LED_CTRL: Final = "Led.Ctrl"
CMD_SET_VER: Final = "Set.Ver"
CMD_MAX_CHARGE_POWER: Final = "Set.MaxChargePower"
CMD_FACTORY_RESET: Final = "Reset.Factory"
CMD_SYS_INFO: Final = "Sys.GetInfo"
CMD_SYS_REBOOT: Final = "Sys.Reboot"
CMD_ERR_GET: Final = "Err.Get"
CMD_ENERGY_DATA: Final = "Energy.GetData"
CMD_TIME_GET: Final = "Time.Get"
CMD_TIME_SET: Final = "Time.Set"

# JSON-RPC error code a device returns for a method its firmware does not
# implement. Time.Get / Time.Set were documented in Open API Rev 4.0, so older
# firmware answers them this way instead of with a usable result.
JSON_RPC_METHOD_NOT_FOUND: Final = -32601

# JSON-RPC error code a device returns when the datagram it received was not a
# usable request. Open API Rev 4.0 documents the accompanying status code 403
# as "abnormal JSON message format, or UDP frame loss": the frame arrived
# damaged or truncated, so the device never saw a valid command. The command
# was therefore not executed and resending it is safe -- unlike -32602, which
# means the device parsed the request and refused a parameter value.
JSON_RPC_PARSE_ERROR: Final = -32700

# Custom status codes a device may put in ``error.data`` when the method is
# missing: Open API Rev 4.0 documents 424 ("this function is not supported")
# and 425 ("unknown method"). Both mean the same as -32601 for capability
# purposes; every other code stays a transient or parameter error.
METHOD_MISSING_STATUS_CODES: Final = frozenset({424, 425})

# Time.Get is a status query, so a clock read must not hold a poll round for
# longer than one of the library's own status requests.
CLOCK_READ_TIMEOUT: Final = 2.5

# Set result values a device may report for a successful write. The Open API
# document spells the boolean as "ture" in every example response, so string
# spellings are accepted alongside real booleans.
TRUTHY_SET_RESULTS: Final = frozenset({True, "true", "True", "ture", "Ture"})

# Discharge depth bounds documented for the DOD.SET command.
DOD_MIN: Final = 30
DOD_MAX: Final = 88

# Power versions documented for the Set.Ver command, in watts.
POWER_VERSIONS: Final = (800, 1200, 1500, 2200, 2500)

# Sys.GetInfo reports the power version as a *code*, not as the watt figure
# Set.Ver takes: 0 -> 2500 W, 1 -> 800 W, 3 -> 2200 W (Venus D), 5 -> 1500 W
# (Venus A). Codes outside this table are firmware versions the Open API does
# not document yet, so they map to nothing rather than to a guessed figure.
POWER_VERSION_CODES: Final[dict[int, int]] = {0: 2500, 1: 800, 3: 2200, 5: 1500}

# All device type strings the firmware may report for a supported model.
# The local API example returns "VenusC"; older firmware uses the VNS* codes.
SUPPORTED_DEVICE_TYPES: Final[frozenset[str]] = frozenset(
    {
        # Venus E / Venus E 3.0
        "VNSE3-0",
        "VenusE",
        "VenusE 3.0",
        "Venus E 3.0",
        "Venus E",
        # Venus A
        "VNSA-0",
        "VenusA",
        "Venus A",
        # Venus D
        "VNSD-0",
        "VenusD",
        "Venus D",
        # Venus E mini: the Open API reports "VNSEM-0" (firmware 301/309),
        # while cloud metadata uses the VNSEMINI-0 model code.
        "VNSEM-0",
        "VNSEMINI-0",
        "VenusEmini",
        "Venus E mini",
        # Venus C is intentionally excluded: its feature set differs from the
        # supported models (the C series power versions are unconfirmed) and it
        # will be added once verified on real hardware.
    }
)

# Only Venus A and Venus D have DC PV inputs; other models never report PV.
PV_DEVICE_TYPES: Final[frozenset[str]] = frozenset(
    {"VNSA-0", "VNSD-0", "VenusA", "VenusD", "Venus A", "Venus D"}
)

# Charge power caps exposed by Set.MaxChargePower, in watts. The Open API
# documents only the ``power`` field and no option set, so this offers the two
# figures the Marstek app uses (baseline and maximum). The list is not narrowed
# per model: a device that does not support 2500 W rejects the write.
MAX_CHARGE_POWER_OPTIONS: Final = (800, 2500)

# Per-model power versions documented for Set.Ver:
#   1200 / 1500 W -> Venus A
#   2200 W        -> Venus D
#   2500 W        -> Venus E
#   1500 W        -> Venus E mini (0.8 kW default, 1.5 kW premium configuration)
# 800 W is the documented baseline for all models. Models not listed here
# accept the full option set and let the device reject unknown values.
POWER_VERSIONS_BY_TYPE: Final[dict[str, tuple[int, ...]]] = {
    "VNSA-0": (800, 1200, 1500),
    "VenusA": (800, 1200, 1500),
    "Venus A": (800, 1200, 1500),
    "VNSD-0": (800, 2200),
    "VenusD": (800, 2200),
    "Venus D": (800, 2200),
    "VNSE3-0": (800, 2500),
    "VenusE": (800, 2500),
    "VenusE 3.0": (800, 2500),
    "Venus E 3.0": (800, 2500),
    "Venus E": (800, 2500),
    "VNSEM-0": (800, 1500),
    "VNSEMINI-0": (800, 1500),
    "VenusEmini": (800, 1500),
    "Venus E mini": (800, 1500),
}


def power_versions_for(device_type: str) -> tuple[int, ...]:
    """Return the documented power versions for a device type.

    Unknown models get the full option set so callers are not blocked from a
    documented value the table happens to omit; the device rejects values it
    does not support.
    """
    return POWER_VERSIONS_BY_TYPE.get(device_type, POWER_VERSIONS)


# Reboot targets documented for the Sys.Reboot command. Type 1 restarts the
# EMS, which is the controller the local API talks to -- effectively a device
# restart; 2 and 3 restart the inverter and the BMS on their own.
REBOOT_EMS: Final = 1
REBOOT_INV: Final = 2
REBOOT_BMS: Final = 3
REBOOT_TARGETS: Final[dict[str, int]] = {
    "ems": REBOOT_EMS,
    "inv": REBOOT_INV,
    "bms": REBOOT_BMS,
}

# Polls between refreshes of the slow-changing status commands (WiFi, BLE,
# energy, system info and errors). They answer within the same poll cycle but
# rarely change, so querying them on every poll only adds UDP round trips.
# EM.GetStatus is not in this group: it is the only source of the CT fields.
EXTRAS_INTERVAL: Final = 5

# Minimum quiet time, in seconds, between a device's last response and the
# next request sent to it. Field logs show Marstek devices silently drop a
# request that arrives within moments of their previous response, while
# requests sent after this much quiet time are answered reliably. The Home
# Assistant integration enables this gap via the client's ``min_request_gap``
# option; the library default keeps it disabled.
REQUEST_QUIET_GAP: Final = 2.5

# Quiet time, in seconds, that a device needs after *any* exchange before it
# will handle the next request. Measured on Venus A v150 and Venus E 3.0
# v1517: a request sent 0.5 s after the previous reply is always lost (0/4 on
# both), 0.8 s mostly works and 1.5 s always works. Unlike
# :data:`REQUEST_QUIET_GAP` -- which the client applies between its own sends
# -- this is the device-side floor a caller must respect when it serialises
# requests from several call sites (poll, control write, clock read).
DEVICE_QUIET_GAP: Final = 0.8

# Highest JSON-RPC id a device can echo back. The firmware stores the id in a
# 16-bit field: a request carrying {"id": 68951} is answered with
# {"id": 3415}, the request id modulo 65536, with the result payload intact
# (captured on Venus E 3.0 v1517 and Venus A v150). The client matches a reply
# to its waiter by id, so an id above this limit makes every reply look
# unsolicited and be dropped -- the device appears silent while it answers.
# Request ids therefore wrap inside 1..65535; the encoder is a single counter
# and there are never more than a handful of requests in flight, so wrapping
# cannot collide with a live id.
REQUEST_ID_LIMIT: Final = 65535

# Minimum pause before sending a write command, in milliseconds. Some
# Marstek devices drop a UDP request that arrives within milliseconds of
# the previous response, so a write issued right after an in-flight poll
# finishes can be silently lost. This settle delay lets the device return
# to its receive loop first.
WRITE_SETTLE_MS: Final = 500

# How many times a write command is retried when the device stays silent or
# answers with a parse error. Measured on Venus A v150 and Venus E 3.0 v1517:
# even at 10 s spacing 25-33% of writes get no reply, and a further ~10% come
# back as -32700/403 ("UDP frame loss"), so one retry does not hide the
# device's own flakiness from automations and the UI.
WRITE_MAX_RETRIES: Final = 2

# Pause before retrying a write that the device answered with a parse error,
# in seconds. A device ignores a request that arrives within ~0.5 s of its
# previous reply (0/4 answered at 0.5 s, 3/3 at 0.8 s on both models), so an
# immediate resend would be dropped and the retry wasted. 1.2 s clears that
# window with margin and was answered 4/4 in the same test.
WRITE_RETRY_DELAY: Final = 1.2

# How often the UDP listener watchdog checks that the background receive
# task is alive and draining the socket. A dead or stuck listener means
# replies are never read (the OS receive buffer fills and drops them) while
# sends still succeed, which looks exactly like a device that never answers.
LISTENER_WATCHDOG_INTERVAL: Final = 30.0

# If the listener task is alive but has not successfully read a packet for
# this long AND it had read one earlier this session, it is presumed stuck:
# a healthy listener simply blocks on recvfrom waiting for the next reply,
# so a transition from "was receiving" to "long silence" means it stopped
# draining. The watchdog then restarts it and rebounds the socket.
LISTENER_STUCK_SILENCE: Final = 120.0

# Consecutive OSError failures from sock_recvfrom indicate the socket
# itself is bad; after this many in a row the socket is closed and rebound.
RECV_ERROR_REBIND_THRESHOLD: Final = 5
