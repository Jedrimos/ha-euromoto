"""Live timing client for livetiming.raceresults.de (Bike Promotion / Orbits).

Protocol, taken from the official web client (assets/js/stable.js):

* Channel list: ``wss://livetiming.raceresults.de:8000``
  send ``get_channels$$$$$<client_id>`` →
  ``{"command": "channels", "data": {"c1": {"eventname", "runname",
  "groupname", "trackname", "tracklength", "flag"}, …}}``
* Channel ``cN``: ``wss://livetiming.raceresults.de:<8000 + N*5>``
  send ``register_client$$$$$cN$$$$$<client_id>$$$$$<code>`` →
  repeated ``{"command": "result", "data": {"Details": {…},
  "Results": [{…}], "Announcements": [{"time", "text"}], …}}``
  or ``{"command": "error", "data": "<message>"}``.

``Details.flag`` is one of green / warmup / yellow / red / finish / stop.

The earlier implementation assumed an ASP.NET SignalR hub – that endpoint
never existed, which is why live data never arrived.
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
from dataclasses import dataclass, field
from typing import Any, Callable

import aiohttp

_LOGGER = logging.getLogger(__name__)

_HOST = "livetiming.raceresults.de"
_INDEX_PORT = 8000
_CLIENT_ID = "1000"  # what the official page sends
_SEP = "$$$$$"
_SERIES_RE = re.compile(r"\b(IDM|EURO\s*MOTO)\b", re.I)
_HEADERS = {
    "Origin": f"https://{_HOST}",
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
    ),
}
_KNOWN_FLAGS = {"green", "warmup", "yellow", "red", "finish", "stop"}


def channel_port(channel: str) -> int:
    m = re.search(r"\d+", channel or "")
    return _INDEX_PORT + (int(m.group(0)) * 5 if m else 5)


@dataclass
class LiveSession:
    name: str = ""          # run name, e.g. "Race 1"
    group: str = ""         # class, e.g. "EURO MOTO SUPERBIKE"
    event: str = ""
    track: str = ""
    flag: str = "unknown"
    time_of_day: str = ""
    race_time: str = ""
    time_to_go: str = ""
    laps: str = ""
    laps_to_go: str = ""
    best_lap: str = ""
    best_lap_by: str = ""
    elapsed_us: int = 0     # kept for backwards compatibility


@dataclass
class LiveRow:
    position: int = 0
    number: str = ""
    name: str = ""
    cls: str = ""
    team: str = ""
    nation: str = ""
    laps: str = ""
    gap: str = ""
    diff: str = ""
    last_lap: str = ""
    best_lap: str = ""
    sectors: list[str] = field(default_factory=list)
    status: str = "racing"  # racing / pit / out / finished


@dataclass
class LiveIncident:
    timestamp: str = ""
    rider: str = ""
    number: str = ""
    text: str = ""
    kind: str = ""  # crash, penalty, flag, sc, info


@dataclass
class LiveTimingState:
    session: LiveSession = field(default_factory=LiveSession)
    rows: list[LiveRow] = field(default_factory=list)
    incidents: list[LiveIncident] = field(default_factory=list)
    connected: bool = False
    channel: str = ""
    channels: dict[str, dict[str, Any]] = field(default_factory=dict)
    error: str = ""


def us_to_laptime(value: int | str | None) -> str:
    """Microseconds → 'M:SS.mmm'. Strings (already formatted) pass through."""
    if isinstance(value, str):
        return value
    if not value or value <= 0:
        return ""
    total_ms = value / 1000
    minutes = int(total_ms // 60_000)
    seconds = (total_ms % 60_000) / 1000
    return f"{minutes}:{seconds:06.3f}" if minutes else f"{seconds:.3f}"


def _s(v: Any) -> str:
    return "" if v is None else str(v).strip()


def _classify_incident(text: str) -> str:
    t = text.lower()
    if "crash" in t or "sturz" in t or "fall" in t:
        return "crash"
    if "penalty" in t or "strafe" in t or "long lap" in t or "ride through" in t or "investigation" in t or "stewards" in t:
        return "penalty"
    if "safety car" in t:
        return "sc"
    if "red flag" in t or "rote flagge" in t or "flag" in t:
        return "flag"
    return "info"


def parse_result_message(data: dict[str, Any], state: LiveTimingState) -> None:
    """Apply a ``result`` payload to the state (pure, testable)."""
    details = data.get("Details") or {}
    s = state.session
    flag = _s(details.get("flag")).lower()
    s.flag = flag if flag in _KNOWN_FLAGS else (flag or "unknown")
    s.name = _s(details.get("runname"))
    s.group = _s(details.get("groupname"))
    s.event = _s(details.get("eventname"))
    s.track = _s(details.get("trackname"))
    s.time_of_day = _s(details.get("timeofday"))
    s.race_time = _s(details.get("racetime"))
    s.time_to_go = _s(details.get("timetogo"))
    s.laps = _s(details.get("laps"))
    s.laps_to_go = _s(details.get("lapstogo"))
    s.best_lap = _s(details.get("bestlaptime") or details.get("bestlap"))
    s.best_lap_by = _s(details.get("bestlapby"))

    rows: list[LiveRow] = []
    for r in data.get("Results") or []:
        name = _s(r.get("fullname") or r.get("name"))
        if not name:
            name = " ".join(x for x in (_s(r.get("firstname")), _s(r.get("lastname"))) if x)
        pos_raw = _s(r.get("position"))
        try:
            pos = int(pos_raw)
        except ValueError:
            pos = 0
        sectors = [
            _s(r.get(f"section{i}")) for i in range(10) if _s(r.get(f"section{i}"))
        ]
        marker = _s(r.get("marker")).lower()
        status = "racing"
        if "pit" in marker or marker in ("in", "p"):
            status = "pit"
        elif pos == 0 and pos_raw.upper() in ("DNF", "DNS", "DQ", "DSQ", "NC"):
            status = "out"
        elif s.flag == "finish":
            status = "finished"
        rows.append(LiveRow(
            position=pos,
            number=_s(r.get("no") or r.get("regnumber")),
            name=name,
            cls=_s(r.get("class")),
            team=_s(r.get("team")),
            nation=_s(r.get("nationality") or r.get("nation")),
            laps=_s(r.get("laps")),
            gap=_s(r.get("gap")),
            diff=_s(r.get("difference")),
            last_lap=_s(r.get("lasttime")),
            best_lap=_s(r.get("besttime")),
            sectors=sectors,
            status=status,
        ))
    rows.sort(key=lambda x: (x.position == 0, x.position))
    state.rows = rows

    incidents: list[LiveIncident] = []
    for a in reversed(data.get("Announcements") or []):  # newest first
        text = _s(a.get("text") if isinstance(a, dict) else a)
        if not text:
            continue
        m = re.search(r"#\s*(\d{1,3})", text)
        number = m.group(1) if m else ""
        rider = next((r.name for r in rows if number and r.number == number), "")
        incidents.append(LiveIncident(
            timestamp=_s(a.get("time")) if isinstance(a, dict) else "",
            rider=rider,
            number=number,
            text=text,
            kind=_classify_incident(text),
        ))
    state.incidents = incidents[:30]


def pick_channel(channels: dict[str, dict[str, Any]], fallback: str) -> str:
    """Prefer a channel running our championship; running sessions first."""
    def score(item: tuple[str, dict[str, Any]]) -> tuple[int, int]:
        _, ch = item
        text = " ".join(_s(ch.get(k)) for k in ("eventname", "event_name", "groupname", "runname"))
        ours = 1 if _SERIES_RE.search(text) else 0
        running = 1 if _s(ch.get("flag")).lower() not in ("stop", "") else 0
        return ours, running

    ours = [(k, v) for k, v in channels.items() if isinstance(v, dict)]
    if ours:
        best_key, best = max(ours, key=score)
        if score((best_key, best))[0]:
            return best_key
    return fallback


class EuroMotoLiveTiming:
    """Keeps a WebSocket open to the live timing channel during race weekends."""

    def __init__(self, session: aiohttp.ClientSession, tenant_id: str = "c1") -> None:
        self._session = session
        self._fallback_channel = tenant_id or "c1"
        self._state = LiveTimingState(channel=self._fallback_channel)
        self._task: asyncio.Task | None = None
        self._callbacks: list[Callable[[LiveTimingState], None]] = []

    @property
    def state(self) -> LiveTimingState:
        return self._state

    def add_update_callback(self, cb: Callable[[LiveTimingState], None]) -> None:
        self._callbacks.append(cb)

    def _notify(self) -> None:
        for cb in self._callbacks:
            try:
                cb(self._state)
            except Exception:  # noqa: BLE001
                _LOGGER.exception("Live timing callback failed")

    async def async_start(self) -> None:
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(self._run(), name="euromoto_live_timing")

    async def async_stop(self) -> None:
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except (asyncio.CancelledError, Exception):  # noqa: BLE001
                pass
            self._task = None
        if self._state.connected:
            self._state.connected = False
            self._notify()

    async def _discover_channel(self) -> str:
        url = f"wss://{_HOST}:{_INDEX_PORT}"
        try:
            async with self._session.ws_connect(url, headers=_HEADERS, timeout=15, heartbeat=30) as ws:
                await ws.send_str(f"get_channels{_SEP}{_CLIENT_ID}")
                async with asyncio.timeout(15):
                    async for msg in ws:
                        if msg.type != aiohttp.WSMsgType.TEXT:
                            continue
                        obj = json.loads(msg.data)
                        if obj.get("command") == "channels" and isinstance(obj.get("data"), dict):
                            self._state.channels = obj["data"]
                            return pick_channel(obj["data"], self._fallback_channel)
        except Exception as exc:  # noqa: BLE001
            _LOGGER.debug("Live timing channel discovery failed: %s", exc)
        return self._fallback_channel

    async def _run(self) -> None:
        backoff = 5
        while True:
            channel = await self._discover_channel()
            self._state.channel = channel
            try:
                await self._listen(channel)
                backoff = 5
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001
                self._state.error = f"{type(exc).__name__}: {exc}"
                _LOGGER.debug("Live timing [%s] disconnected: %s – retry in %ss", channel, exc, backoff)
            if self._state.connected:
                self._state.connected = False
                self._notify()
            await asyncio.sleep(backoff)
            backoff = min(backoff * 2, 300)

    async def _listen(self, channel: str) -> None:
        url = f"wss://{_HOST}:{channel_port(channel)}"
        _LOGGER.debug("Live timing: connecting to %s (%s)", url, channel)
        async with self._session.ws_connect(url, headers=_HEADERS, timeout=20, heartbeat=30) as ws:
            await ws.send_str(f"register_client{_SEP}{channel}{_SEP}{_CLIENT_ID}{_SEP}")
            self._state.connected = True
            self._state.error = ""
            self._notify()
            # Re-check the channel list every 5 min: another channel may go live
            loop = asyncio.get_running_loop()
            recheck_at = loop.time() + 300
            async for msg in ws:
                if msg.type == aiohttp.WSMsgType.TEXT:
                    try:
                        obj = json.loads(msg.data)
                    except ValueError:
                        continue
                    if not isinstance(obj, dict):
                        continue
                    if obj.get("command") == "error":
                        self._state.error = _s(obj.get("data"))
                        raise RuntimeError(self._state.error or "live timing error")
                    if obj.get("command") == "result" and isinstance(obj.get("data"), dict):
                        parse_result_message(obj["data"], self._state)
                        self._notify()
                elif msg.type in (aiohttp.WSMsgType.CLOSED, aiohttp.WSMsgType.ERROR):
                    break
                if loop.time() > recheck_at and self._state.session.flag in ("stop", "unknown"):
                    return  # reconnect → rediscover channel
