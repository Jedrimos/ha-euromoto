"""PDF parsing for championship standings, session results and starting grids.

All PDFs come from the Orbits/MyLaps timing software used by Bike Promotion
(results.bike-promotion.com). Layouts verified against the real 2026 files:

* Standings ("Punktestände …_SUPERBIKE.pdf"): a real table with the header
  P | # | NAME | NAT | MOTORCYCLE | FMN | TIRE | TEAM | TOTAL | Gap | R1 … R14
* Session results (race, superpole, qualifying, practice, warm-up): text
  laid out in columns under a header such as
  Pos | No. | Name | Class | bike | Nat | Laps | Diff | Gap | Best Tm | In Lap | Points
  The columns differ per session type, so rows are split by the x position
  of the header words rather than by a fixed column order.
* Starting grid: a graphical grid; riders are read as "<no> First LAST" word
  blocks in reading order.
"""
from __future__ import annotations

import io
import logging
import re
from typing import Any

import aiohttp

from .const import NATION_FLAGS, PDF_BASE_URL, PDF_URL_TEMPLATES, SCRAPER_HEADERS

_LOGGER = logging.getLogger(__name__)

# IOC/FIM 3-letter codes used in the PDFs → ISO-2 for flags
_NATION_3_TO_2: dict[str, str] = {
    "GER": "DE", "DEU": "DE", "AUT": "AT", "SUI": "CH", "CHE": "CH", "NED": "NL",
    "NLD": "NL", "CZE": "CZ", "ITA": "IT", "ESP": "ES", "FRA": "FR", "GBR": "GB",
    "BEL": "BE", "POL": "PL", "HUN": "HU", "SVK": "SK", "SLO": "SI", "SVN": "SI",
    "CRO": "HR", "HRV": "HR", "EST": "EE", "LAT": "LV", "LTU": "LT", "FIN": "FI",
    "SWE": "SE", "NOR": "NO", "DEN": "DK", "DNK": "DK", "POR": "PT", "PRT": "PT",
    "AUS": "AU", "USA": "US", "JPN": "JP", "RSA": "ZA", "ZAF": "ZA", "UKR": "UA",
    "ROU": "RO", "TUR": "TR", "GRE": "GR", "GRC": "GR", "BRA": "BR", "ARG": "AR",
    "IRL": "IE", "LUX": "LU", "SRB": "RS", "BUL": "BG", "BGR": "BG", "NZL": "NZ",
    "CAN": "CA", "THA": "TH", "MAS": "MY", "INA": "ID",
}

NATION_FLAGS_EXTRA = {"EE": "🇪🇪", "LV": "🇱🇻", "LT": "🇱🇹", "IE": "🇮🇪", "LU": "🇱🇺",
                      "RS": "🇷🇸", "BG": "🇧🇬", "NZ": "🇳🇿", "CA": "🇨🇦", "TH": "🇹🇭",
                      "MY": "🇲🇾", "ID": "🇮🇩"}


def _flag(nation: str | None) -> str:
    if not nation:
        return ""
    code = nation.strip().upper()
    code = _NATION_3_TO_2.get(code, code)
    return NATION_FLAGS.get(code) or NATION_FLAGS_EXTRA.get(code, "")


def _pdf_urls(cls: str, year: int) -> list[str]:
    """Known standings URL patterns - fallback when the results index is unavailable."""
    return [tpl.format(base=PDF_BASE_URL, year=year, cls=cls.upper()) for tpl in PDF_URL_TEMPLATES]


def _num(raw: str | None) -> float | int | None:
    if raw is None:
        return None
    s = str(raw).strip().replace(",", ".")
    if not s:
        return None
    try:
        f = float(s)
    except ValueError:
        return None
    return int(f) if f.is_integer() else f


def _rider_number(raw: str | None) -> int | str | None:
    """'28' → 28, 'G27' (guest rider) → 'G27'."""
    if not raw:
        return None
    raw = raw.strip()
    if raw.isdigit():
        return int(raw)
    return raw if re.fullmatch(r"G?\d{1,3}", raw) else None


def _title_name(name: str | None) -> str | None:
    """'Markus REITERBERGER' → 'Markus Reiterberger' (keeps 'Jan-Ole', 'De Vleeschauwer')."""
    if not name:
        return name
    parts = []
    for p in name.split():
        letters = [c for c in p if c.isalpha()]
        if len(letters) >= 2 and all(c.isupper() for c in letters):
            p = "-".join(x.capitalize() for x in p.split("-"))
        parts.append(p)
    return " ".join(parts)


# ---------------------------------------------------------------------------
# Standings
# ---------------------------------------------------------------------------

_STANDINGS_HEADER = {
    "p": "pos", "pos": "pos", "#": "number", "no.": "number", "nr": "number",
    "name": "name", "nat": "nation", "motorcycle": "bike", "bike": "bike",
    "fmn": "fmn", "tire": "tire", "team": "team", "total": "points", "gap": "gap",
}


def _parse_standings_pdf(data: bytes) -> list[dict[str, Any]]:
    """Extract standings rows, mapping columns by header name.

    The previous version took the *last* column as points - that is the last
    race's result (R14), not the championship total.
    """
    import pdfplumber  # lazy import – heavy

    results: list[dict[str, Any]] = []
    seen: set[int] = set()
    header: dict[int, str] | None = None
    with pdfplumber.open(io.BytesIO(data)) as pdf:
        for page in pdf.pages:
            for table in page.extract_tables():
                for row in table:
                    if not row:
                        continue
                    cells = [(c or "").strip() for c in row]
                    lowered = [c.lower() for c in cells]
                    if "name" in lowered and any(c.startswith("tot") for c in lowered):
                        header = {}
                        for i, c in enumerate(lowered):
                            key = _STANDINGS_HEADER.get(c)
                            if key is None and re.fullmatch(r"r\d{1,2}", c):
                                key = c  # per-race points
                            # The PDF export sometimes splits "TOTAL | Gap"
                            # as "TOTA | LGap" - match by prefix/substring.
                            if key is None and c.startswith("tot"):
                                key = "points"
                            if key is None and "gap" in c:
                                key = "gap"
                            if key:
                                header[i] = key
                        continue
                    if not cells[0].isdigit():
                        continue
                    rec: dict[str, Any] = {}
                    if header:
                        for i, key in header.items():
                            if i < len(cells):
                                rec[key] = cells[i]
                    else:
                        # Header not found (layout change) - best effort
                        rec = {"pos": cells[0], "number": cells[1] if len(cells) > 1 else "",
                               "name": cells[2] if len(cells) > 2 else "",
                               "nation": cells[3] if len(cells) > 3 else "",
                               "bike": cells[4] if len(cells) > 4 else ""}
                    pos = int(cells[0])
                    if pos in seen:
                        continue
                    seen.add(pos)
                    races = {
                        k.upper(): v for k, v in rec.items()
                        if re.fullmatch(r"r\d{1,2}", k) and v
                    }
                    nation = rec.get("nation") or None
                    results.append({
                        "pos": pos,
                        "number": _rider_number(rec.get("number")),
                        "name": _title_name(rec.get("name")) or None,
                        "nation": nation,
                        "flag": _flag(nation),
                        "bike": rec.get("bike") or None,
                        "team": rec.get("team") or None,
                        "points": _num(rec.get("points")),
                        "gap": _num(rec.get("gap")),
                        "race_points": races,
                    })
    results.sort(key=lambda r: r["pos"])
    return results


# ---------------------------------------------------------------------------
# Session results (race / superpole / qualifying / practice / warm-up)
# ---------------------------------------------------------------------------

_HEADER_WORDS = {
    "pos": "pos", "p": "pos", "no.": "number", "no": "number", "#": "number",
    "name": "name", "nat": "nation", "class": "class", "bike": "bike",
    "motorcycle": "bike", "team": "team", "tire": "tire", "laps": "laps",
    "diff": "diff", "gap": "gap", "points": "points", "best tm": "best_time",
    "overall best": "best_time", "best": "best_time", "in lap": "best_lap_no",
    "in session": "best_session", "q1 best": "q1", "q2 best": "q2", "q3 best": "q3",
    "time": "time", "total": "total",
}
_MULTI = {
    ("best", "tm"), ("in", "lap"), ("in", "session"), ("overall", "best"),
    ("q1", "best"), ("q2", "best"), ("q3", "best"),
}
_TEXT_COLS = {"name", "class", "bike", "team", "tire", "nation", "best_session"}
_NUMERIC_RE = re.compile(r"^(G?\d+|[\d:.,+-]+|DNF|DNS|DQ|DSQ|NC|NS|EX|DNQ)$", re.I)
_STOP_RE = re.compile(r"^(Announcements|Margin|Timekeeping|Fastest|Weather)\b", re.I)
_POS_RE = re.compile(r"^(\d{1,3}|DNF|DNS|DQ|DSQ|NC|NS|EX|DNQ)$", re.I)
_SESSION_TITLE_RE = re.compile(
    r"^(RACE\s*\d|Superpole\s*\d|Superpole Pre-Practice|Q\d(?:\s*\+\s*Q\d)*|"
    r"Qualifying\s*\d|Warm\s*-?up|Free practice\s*\d|FP\d(?:\s*\+\s*FP\d)*)",
    re.I,
)


def _group_rows(words: list[dict], tol: float = 7.0) -> list[list[dict]]:
    rows: list[list[dict]] = []
    for w in sorted(words, key=lambda w: (w["top"], w["x0"])):
        if rows and w["top"] - rows[-1][0]["top"] <= tol:
            rows[-1].append(w)
        else:
            rows.append([w])
    return [sorted(r, key=lambda w: w["x0"]) for r in rows]


def _header_columns(row: list[dict]) -> list[dict] | None:
    texts = [w["text"].lower() for w in row]
    if not ({"pos", "p"} & set(texts)) or "name" not in texts:
        return None
    cols: list[dict] = []
    i = 0
    while i < len(row):
        t = texts[i]
        if i + 1 < len(row) and (t, texts[i + 1]) in _MULTI:
            cols.append({"key": _HEADER_WORDS[f"{t} {texts[i + 1]}"],
                         "x0": row[i]["x0"], "x1": row[i + 1]["x1"]})
            i += 2
            continue
        key = _HEADER_WORDS.get(t)
        if key:
            cols.append({"key": key, "x0": row[i]["x0"], "x1": row[i]["x1"]})
        i += 1
    seen: dict[str, int] = {}
    for c in cols:
        n = seen.get(c["key"], 0)
        seen[c["key"]] = n + 1
        if n:
            c["key"] = f"{c['key']}_{n + 1}"
    return cols


def _assign_row(row: list[dict], cols: list[dict]) -> dict[str, str]:
    """Distribute a row's words over the header columns.

    Text columns (name, bike, team …) are left-aligned: a word belongs to the
    text column whose span [x0, next column x0) contains its start. Numbers
    are right-aligned under their header, so they go to the numeric column
    with the nearest centre - except numbers inside a text span (the "1000"
    in "BMW M 1000 RR"), unless the number runs into the next column (a
    right-aligned "Laps" value that starts left of its header).
    """
    out: dict[str, list[str]] = {}
    num_cols = [c for c in cols if c["key"] not in _TEXT_COLS]
    for w in row:
        text = w["text"]
        is_num = bool(_NUMERIC_RE.match(text))
        target = None
        for i, c in enumerate(cols):
            if c["key"] not in _TEXT_COLS:
                continue
            nxt = cols[i + 1] if i + 1 < len(cols) else None
            end = nxt["x0"] if nxt else 1e9
            if c["x0"] - 3 <= w["x0"] < end - 1:
                if is_num and nxt and nxt["key"] not in _TEXT_COLS and w["x1"] >= nxt["x0"] - 4:
                    break  # right-aligned number of the next column
                if is_num and c["key"] == "nation":
                    break
                target = c["key"]
                break
        if target is None and num_cols:
            wc = (w["x0"] + w["x1"]) / 2
            target = min(num_cols, key=lambda c: abs((c["x0"] + c["x1"]) / 2 - wc))["key"]
        if target:
            out.setdefault(target, []).append(text)
    return {k: " ".join(v) for k, v in out.items()}


def _normalise_session_row(rec: dict[str, str]) -> dict[str, Any]:
    pos_raw = rec.get("pos", "")
    status = None
    pos: int | None = None
    if pos_raw.isdigit():
        pos = int(pos_raw)
    else:
        status = pos_raw.upper() or None
    nation = rec.get("nation") or None
    out: dict[str, Any] = {
        "pos": pos,
        "status": status,
        "number": _rider_number(rec.get("number")),
        "name": _title_name(rec.get("name")),
        "nation": nation,
        "flag": _flag(nation),
        "bike": rec.get("bike") or None,
    }
    for key in ("team", "laps", "diff", "gap", "best_time", "best_lap_no", "points",
                "q1", "q2", "q3", "best_session"):
        val = rec.get(key)
        if val in (None, ""):
            continue
        if key in ("laps", "best_lap_no", "points"):
            out[key] = _num(val)
        else:
            out[key] = val
    if out.get("diff") in ("DNF", "DNS", "DQ", "DSQ") and not status:
        out["status"] = out.pop("diff")
    return out


def parse_session_pdf(data: bytes) -> dict[str, Any]:
    """Parse a race/qualifying/practice result PDF into rows + metadata."""
    import pdfplumber

    result: dict[str, Any] = {"rows": []}
    seen: set[tuple] = set()
    texts: list[str] = []
    with pdfplumber.open(io.BytesIO(data)) as pdf:
        for page in pdf.pages:
            texts.append(page.extract_text() or "")
            cols = None
            for row in _group_rows(page.extract_words()):
                line = " ".join(w["text"] for w in row)
                if cols is None:
                    cols = _header_columns(row)
                    continue
                if _STOP_RE.match(line):
                    break
                if not _POS_RE.match(row[0]["text"]):
                    continue
                rec = _assign_row(row, cols)
                if not rec.get("name"):
                    continue
                key = (rec.get("pos"), rec.get("number"))
                if key in seen:  # page 2 repeats page 1 in some exports
                    continue
                seen.add(key)
                result["rows"].append(_normalise_session_row(rec))

    text = "\n".join(texts)
    m = re.search(r"(\d{2}\.\d{2}\.\d{4})\s+(\d{1,2}:\d{2})", text)
    if m:
        result["date"], result["time"] = m.group(1), m.group(2)
    m = re.search(r"\((\d+)\s*Laps?\)", text)
    if m:
        result["laps"] = int(m.group(1))
    m = re.search(
        r"Best Lap by\s*\n\s*(\S+)\s+(\S+)\s+(\d+:\d{2}\.\d{3})\s+(\S+)\s+(G?\d+)\s*-\s*(.+)",
        text,
    )
    if m:
        result["fastest_lap"] = {
            "time": m.group(3),
            "speed_kmh": _num(m.group(4)),
            "number": _rider_number(m.group(5)),
            "name": _title_name(m.group(6).strip()),
        }
        result["winning_margin"] = m.group(1)
        result["avg_speed_kmh"] = _num(m.group(2))
    for line in [ln.strip() for ln in text.splitlines() if ln.strip()][:6]:
        mm = _SESSION_TITLE_RE.match(line)
        if mm:
            result["session"] = mm.group(1)
            break
    ann = re.search(r"Announcements\s*\n(.*?)(?:\nMargin of Victory|\nTimekeeping)", text, re.S)
    if ann:
        result["announcements"] = [a.strip() for a in ann.group(1).splitlines() if a.strip()][:20]
    return result


# ---------------------------------------------------------------------------
# Starting grid
# ---------------------------------------------------------------------------

_GRID_NUM = re.compile(r"^G?\d{1,3}$")
_PARTICLES = {"VAN", "DE", "DEN", "VON", "DER", "DI", "DA", "LE", "LA", "DEL", "TER"}


def _is_upper_name(t: str) -> bool:
    letters = [c for c in t if c.isalpha()]
    return len(letters) >= 2 and all(c.isupper() for c in letters)


def _is_first_name(t: str) -> bool:
    if re.fullmatch(r"[A-ZÄÖÜ]\.", t):  # initial, e.g. "J. AHRENKIEL-FRELLSEN"
        return True
    return t[:1].isupper() and not _is_upper_name(t) and any(c.islower() for c in t)


def _parse_grid_pdf(data: bytes) -> list[dict[str, Any]]:
    """Read '<no> First LAST' blocks from the graphical grid in reading order."""
    import pdfplumber

    riders: list[dict[str, Any]] = []
    with pdfplumber.open(io.BytesIO(data)) as pdf:
        for row in _group_rows(pdf.pages[0].extract_words(), tol=2.5):
            i = 0
            while i < len(row):
                w = row[i]
                if (
                    _GRID_NUM.match(w["text"]) and i + 1 < len(row)
                    and _is_first_name(row[i + 1]["text"])
                    and row[i + 1]["x0"] - w["x1"] < 12
                ):
                    j = i + 1
                    first: list[str] = []
                    while (j < len(row) and _is_first_name(row[j]["text"])
                           and row[j]["x0"] - row[j - 1]["x1"] < 12):
                        first.append(row[j]["text"])
                        j += 1
                    last: list[str] = []
                    while (j < len(row)
                           and (_is_upper_name(row[j]["text"]) or row[j]["text"] in _PARTICLES)
                           and row[j]["x0"] - row[j - 1]["x1"] < 12):
                        last.append(row[j]["text"])
                        j += 1
                    if first and last:
                        riders.append({"number": w["text"], "name": " ".join(first + last),
                                       "top": w["top"], "x0": w["x0"]})
                        i = j
                        continue
                i += 1
    riders.sort(key=lambda r: (r["top"], r["x0"]))
    return [
        {"grid_pos": i + 1, "number": _rider_number(r["number"]), "name": _title_name(r["name"])}
        for i, r in enumerate(riders)
    ]


# ---------------------------------------------------------------------------
# Fetching
# ---------------------------------------------------------------------------

class EuroMotoPdfParser:
    """Downloads and parses result PDFs; parsed results are cached per URL+size."""

    def __init__(self, session: aiohttp.ClientSession, cache: dict | None = None) -> None:
        self._session = session
        self._cache: dict = cache if cache is not None else {}

    async def _fetch_bytes(self, url: str) -> bytes | None:
        try:
            async with self._session.get(
                url, headers=SCRAPER_HEADERS, timeout=aiohttp.ClientTimeout(total=60)
            ) as resp:
                if resp.status == 404:
                    return None
                resp.raise_for_status()
                return await resp.read()
        except aiohttp.ClientResponseError as exc:
            if exc.status != 404:
                _LOGGER.debug("HTTP error fetching %s: %s", url, exc)
            return None
        except Exception as exc:  # noqa: BLE001
            _LOGGER.debug("Error fetching %s: %s", url, exc)
            return None

    async def _parsed(self, url: str, parser, version: Any = None, hass=None):
        key = (url, version, parser.__name__)
        if version is not None and key in self._cache:
            return self._cache[key]
        data = await self._fetch_bytes(url)
        if data is None:
            return None
        try:
            if hass is not None:
                parsed = await hass.async_add_executor_job(parser, data)
            else:
                parsed = parser(data)
        except Exception as exc:  # noqa: BLE001
            _LOGGER.warning("Error parsing %s: %s", url, exc)
            return None
        if version is not None:
            self._cache[key] = parsed
        return parsed

    async def fetch_standings_url(self, url: str, version: Any = None, hass=None) -> list[dict[str, Any]]:
        return await self._parsed(url, _parse_standings_pdf, version, hass) or []

    async def fetch_session_url(self, url: str, version: Any = None, hass=None) -> dict[str, Any] | None:
        return await self._parsed(url, parse_session_pdf, version, hass)

    async def fetch_grid_url(self, url: str, version: Any = None, hass=None) -> list[dict[str, Any]]:
        return await self._parsed(url, _parse_grid_pdf, version, hass) or []
