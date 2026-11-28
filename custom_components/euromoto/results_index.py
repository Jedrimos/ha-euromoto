"""Auto-discovery of result files on results.bike-promotion.com.

The results site is a static file browser backed by ``scan.php``, which returns
the complete directory tree as JSON. Instead of guessing PDF URLs (which broke
every time the organiser renamed a folder), we read that tree and find files by
pattern:

    Results/
      Championship scores/<year>/<NN SERIES>/Punktestände <SERIES>_<CLASS>.pdf
      Official results/<NN SERIES>/<year>/<SERIES>-<round> <Track> (<dd.mm.-dd.mm.yyyy>)/
          <SERIES> <CLASS>/Race1/RaceResult/<date>_<SERIES>_<CLASS>_Race1_Result.pdf
                          /Race1/Grid/..._Race1_StartingGrid.pdf
                          /Superpole/Superpole 2/..._Superpole_2_Result.pdf
                          /Qualifying/Q1+Q2/..._MergeQualify_Q1+Q2.pdf
                          ...

"SERIES" was "IDM" up to 2025, "EURO MOTO" in 2026 and will be "IDM" again
from 2027 - both are matched. ``scan.php`` accepts the hash of the last
response and returns an empty body when nothing changed, so the 1.6 MB tree is
only downloaded again after new files were uploaded.
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any
from urllib.parse import quote

import aiohttp

from .const import CLASS_SPORTBIKE, CLASS_SUPERBIKE, CLASS_SUPERSPORT, RESULTS_BASE_URL, SCRAPER_HEADERS

_LOGGER = logging.getLogger(__name__)

SCAN_URL = f"{RESULTS_BASE_URL}/scan.php"

# Folder names of the championship itself (not DLC, IBPM, cups, ...)
_SERIES_RE = re.compile(r"\b(EURO\s*MOTO|IDM)\b", re.I)
# "EURO MOTO-07 Hockenheimring (25.09.-27.09.2026)" / "IDM-01 Oschersleben (14.05.-16.05.2027)"
_EVENT_RE = re.compile(
    r"^(?P<series>.+?)\s*-\s*(?P<round>\d{1,2})\s+(?P<track>.+?)\s*"
    r"\((?P<d1>\d{1,2})\.(?P<m1>\d{1,2})?\.?\s*-\s*(?P<d2>\d{1,2})\.(?P<m2>\d{1,2})\.(?P<y>\d{4})\)\s*$"
)

_CLASS_PATTERNS: list[tuple[str, re.Pattern]] = [
    (CLASS_SUPERBIKE, re.compile(r"SUPERBIKE|\bSBK\b", re.I)),
    (CLASS_SUPERSPORT, re.compile(r"SUPERSPORT|\bSSP\b", re.I)),
    (CLASS_SPORTBIKE, re.compile(r"SPORTBIKE|\bSPB\b", re.I)),
]


def class_for_name(name: str) -> str | None:
    for cls, pattern in _CLASS_PATTERNS:
        if pattern.search(name):
            return cls
    return None


def file_url(path: str) -> str:
    return f"{RESULTS_BASE_URL}/{quote(path)}"


def _version_rank(name: str) -> tuple[int, int, int]:
    """Higher = newer correction ('final' > 'amended.2' > 'amended' > original)."""
    n = name.lower()
    final = 1 if "final" in n else 0
    m = re.search(r"amended[ ._-]*(\d+)", n)
    amended = int(m.group(1)) if m else (1 if "amended" in n else 0)
    restart = 1 if "re.start" in n or "restart" in n else 0
    return final, amended, restart


def _pick(files: list[dict], pattern: re.Pattern, exclude: re.Pattern | None = None) -> dict | None:
    cands = [
        f for f in files
        if pattern.search(f["name"]) and not (exclude and exclude.search(f["name"]))
    ]
    if not cands:
        return None
    return max(cands, key=lambda f: _version_rank(f["name"]))


def _files_below(node: dict) -> list[dict]:
    out: list[dict] = []
    stack = [node]
    while stack:
        n = stack.pop()
        if n.get("type") == "file":
            out.append(n)
        else:
            stack.extend(n.get("items") or [])
    return out


def _child(node: dict | None, pred) -> dict | None:
    if not node:
        return None
    for c in node.get("items") or []:
        if c.get("type") == "folder" and pred(c["name"]):
            return c
    return None


_SUPPORT_RE = re.compile(r"Cup|Superstock|Stock|Twin|Junior|Trophy|Challenge|Bagger|Camp", re.I)
_NOT_RIDER_STANDINGS = re.compile(r"Marken|Manufacturer|Team", re.I)
_NOT_PORTRAIT = re.compile(r"Landscape|LapTimes|LapChart|Leader", re.I)
_SESSION_PATTERNS: dict[str, tuple[re.Pattern, re.Pattern | None]] = {
    "race1": (re.compile(r"_Race1_Result", re.I), _NOT_PORTRAIT),
    "race2": (re.compile(r"_Race2_Result", re.I), _NOT_PORTRAIT),
    "race3": (re.compile(r"_Race3_Result", re.I), _NOT_PORTRAIT),
    "grid1": (re.compile(r"_Race1_.*StartingGrid", re.I), re.compile(r"Reduced", re.I)),
    "grid2": (re.compile(r"_Race2_.*StartingGrid", re.I), re.compile(r"Reduced", re.I)),
    "superpole2": (re.compile(r"_Superpole_2_Result", re.I), _NOT_PORTRAIT),
    "superpole1": (re.compile(r"_Superpole_1_Result", re.I), _NOT_PORTRAIT),
    "qualifying": (re.compile(r"MergeQualify", re.I), None),
    "q2": (re.compile(r"_(Qualifying_2|Q2)_Result", re.I), _NOT_PORTRAIT),
    "q1": (re.compile(r"_(Qualifying_1|Q1)_Result", re.I), _NOT_PORTRAIT),
    "warmup": (re.compile(r"_Warmup_Result", re.I), _NOT_PORTRAIT),
    "practice": (re.compile(r"MergePractice", re.I), None),
    "fp3": (re.compile(r"_free_practice_3_Result", re.I), _NOT_PORTRAIT),
    "fp2": (re.compile(r"_free_practice_2_Result", re.I), _NOT_PORTRAIT),
    "fp1": (re.compile(r"_free_practice_1_Result", re.I), _NOT_PORTRAIT),
}


@dataclass
class ResultEvent:
    season: int
    round: int
    track: str
    date_start: datetime
    date_end: datetime
    path: str
    # class -> session key ("race1", "grid1", "superpole2", ...) -> file path
    sessions: dict[str, dict[str, str]] = field(default_factory=dict)


@dataclass
class ResultsIndex:
    hashload: str = ""
    tree: dict[str, Any] | None = None
    events: dict[int, list[ResultEvent]] = field(default_factory=dict)
    standings: dict[int, dict[str, str]] = field(default_factory=dict)
    # path -> file size; used as cache version (standings PDFs keep their name
    # but are overwritten after every race)
    sizes: dict[str, int] = field(default_factory=dict)

    def seasons(self) -> list[int]:
        return sorted(set(self.events) | set(self.standings))

    def latest_event_with(
        self, season: int, cls: str, keys: tuple[str, ...]
    ) -> ResultEvent | None:
        """Most recent event of a season that has any of the given sessions for cls."""
        for ev in reversed(self.events.get(season, [])):
            sessions = ev.sessions.get(cls, {})
            if any(k in sessions for k in keys):
                return ev
        return None

    def event(self, season: int, round_num: int) -> ResultEvent | None:
        return next((e for e in self.events.get(season, []) if e.round == round_num), None)


def _parse_event_folder(node: dict, season: int) -> ResultEvent | None:
    m = _EVENT_RE.match(node["name"])
    if not m:
        return None
    try:
        y = int(m["y"])
        m2 = int(m["m2"])
        m1 = int(m["m1"]) if m["m1"] else m2
        start = datetime(y, m1, int(m["d1"]))
        end = datetime(y, m2, int(m["d2"]))
    except ValueError:
        return None
    ev = ResultEvent(
        season=season,
        round=int(m["round"]),
        track=m["track"].strip(),
        date_start=start,
        date_end=end,
        path=node["path"],
    )
    for cls_node in node.get("items") or []:
        if cls_node.get("type") != "folder":
            continue
        # Only the championship classes ("EURO MOTO SUPERBIKE"), not
        # "Pro Superstock Cup", "ZX-6R Cup" etc. Accept a bare "SUPERBIKE"
        # too, in case the series name is dropped from class folders.
        if not _SERIES_RE.search(cls_node["name"]) and _SUPPORT_RE.search(cls_node["name"]):
            continue
        cls = class_for_name(cls_node["name"])
        if not cls:
            continue
        files = _files_below(cls_node)
        sessions: dict[str, str] = {}
        for key, (pattern, exclude) in _SESSION_PATTERNS.items():
            f = _pick(files, pattern, exclude)
            if f:
                sessions[key] = f["path"]
        ev.sessions[cls] = sessions
    return ev


def build_index(tree: dict[str, Any]) -> ResultsIndex:
    """Turn the scan.php tree into events and standings per season."""
    idx = ResultsIndex(tree=None, hashload=str(tree.get("hashload") or ""))
    official = _child(tree, lambda n: n.lower().startswith("official results"))
    scores = _child(tree, lambda n: n.lower().startswith("championship scores"))

    # Official results/<NN SERIES>/<year>/<event folders>
    for series in (official or {}).get("items") or []:
        if series.get("type") != "folder" or not _SERIES_RE.search(series["name"]):
            continue
        for year_node in series.get("items") or []:
            ym = re.match(r"^(\d{4})\b", year_node.get("name", ""))
            if year_node.get("type") != "folder" or not ym:
                continue
            season = int(ym.group(1))
            for ev_node in year_node.get("items") or []:
                if ev_node.get("type") != "folder":
                    continue
                ev = _parse_event_folder(ev_node, season)
                if ev:
                    idx.events.setdefault(season, []).append(ev)
    for evs in idx.events.values():
        evs.sort(key=lambda e: (e.round, e.date_start))
    # Record sizes only for files we reference
    wanted = {p for evs in idx.events.values() for e in evs for s in e.sessions.values() for p in s.values()}

    # Championship scores/<year>/<NN SERIES>/Punktestände ..._<CLASS>.pdf
    for year_node in (scores or {}).get("items") or []:
        ym = re.match(r"^(\d{4})$", year_node.get("name", "").strip())
        if year_node.get("type") != "folder" or not ym:
            continue
        season = int(ym.group(1))
        for series in year_node.get("items") or []:
            if series.get("type") != "folder" or not _SERIES_RE.search(series["name"]):
                continue
            files = [f for f in _files_below(series) if f["name"].lower().endswith(".pdf")]
            for cls, pattern in _CLASS_PATTERNS:
                # Rider standings only - not the manufacturer/team tables
                cls_files = [
                    x for x in files
                    if pattern.search(x["name"])
                    and not _NOT_RIDER_STANDINGS.search(x["name"])
                ]
                if cls_files:
                    f = max(cls_files, key=lambda x: _version_rank(x["name"]))
                    idx.standings.setdefault(season, {})[cls] = f["path"]
                    wanted.add(f["path"])

    def _sizes(n: dict) -> None:
        if n.get("type") == "file":
            if n.get("path") in wanted:
                idx.sizes[n["path"]] = int(n.get("size") or 0)
            return
        for c in n.get("items") or []:
            _sizes(c)

    _sizes(tree)
    return idx


class ResultsIndexClient:
    """Fetches and caches the results tree (re-downloads only on change)."""

    def __init__(self) -> None:
        self.index: ResultsIndex | None = None
        self.last_error: str | None = None
        self.consecutive_failures = 0

    async def async_refresh(self, session: aiohttp.ClientSession) -> ResultsIndex | None:
        hashload = self.index.hashload if self.index else ""
        try:
            async with session.get(
                SCAN_URL,
                params={"fullscan": "false", "hashload": hashload},
                headers={**SCRAPER_HEADERS, "Accept": "application/json, */*"},
                timeout=aiohttp.ClientTimeout(total=60),
            ) as resp:
                resp.raise_for_status()
                body = await resp.text()
        except Exception as exc:  # noqa: BLE001
            self.consecutive_failures += 1
            self.last_error = f"{type(exc).__name__}: {exc}"
            _LOGGER.debug("Results index fetch failed: %s", exc)
            return self.index
        if not body.strip():
            # Unchanged since last fetch
            self.consecutive_failures = 0
            self.last_error = None
            return self.index
        try:
            import json

            tree = json.loads(body)
            self.index = build_index(tree)
            self.consecutive_failures = 0
            self.last_error = None
            _LOGGER.debug(
                "Results index: seasons %s, events %s",
                self.index.seasons(),
                {k: len(v) for k, v in self.index.events.items()},
            )
        except Exception as exc:  # noqa: BLE001
            self.consecutive_failures += 1
            self.last_error = f"parse: {exc}"
            _LOGGER.warning("Could not parse results index: %s", exc)
        return self.index
