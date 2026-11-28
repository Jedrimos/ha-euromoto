"""Parser tests against real result PDFs from results.bike-promotion.com (2026)."""
from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

pytest.importorskip("pdfplumber")

from custom_components.euromoto.pdf_parser import (  # noqa: E402
    EuroMotoPdfParser,
    _flag,
    _parse_grid_pdf,
    _parse_standings_pdf,
    _pdf_urls,
    _title_name,
    parse_session_pdf,
)

FIX = Path(__file__).parent / "fixtures"


def _read(name: str) -> bytes:
    return (FIX / name).read_bytes()


class TestHelpers:
    def test_flag_iso2_and_ioc(self):
        assert _flag("DE") == "🇩🇪"
        assert _flag("GER") == "🇩🇪"
        assert _flag("NED") == "🇳🇱"
        assert _flag("CZE") == "🇨🇿"
        assert _flag("EST") == "🇪🇪"
        assert _flag(None) == ""
        assert _flag("XX") == ""

    def test_title_name(self):
        assert _title_name("Markus REITERBERGER") == "Markus Reiterberger"
        assert _title_name("Jan-Ole JÄHNIG") == "Jan-Ole Jähnig"
        assert _title_name("Luca DE VLEESCHAUWER") == "Luca De Vleeschauwer"
        assert _title_name("J. AHRENKIEL-FRELLSEN") == "J. Ahrenkiel-Frellsen"

    def test_fallback_urls_include_both_spellings(self):
        urls = _pdf_urls("Superbike", 2027)
        assert any("EURO%20MOTO_SUPERBIKE" in u for u in urls)
        assert any("IDM_SUPERBIKE" in u for u in urls)


class TestStandings:
    def test_sportbike_final_2026(self):
        rows = _parse_standings_pdf(_read("spb_standings.pdf"))
        assert len(rows) == 23
        leader = rows[0]
        assert leader["pos"] == 1
        assert leader["number"] == 23
        assert leader["name"] == "Stepan Zuda"
        assert leader["nation"] == "CZE"
        assert leader["flag"] == "🇨🇿"
        assert leader["bike"] == "Triumph Daytona 660"
        assert leader["team"] == "Freudenberg RORA-PALIGO Racing"

    def test_points_are_total_not_last_race(self):
        """Regression: the old parser returned the last column (R14) as points."""
        rows = _parse_standings_pdf(_read("spb_standings.pdf"))
        assert rows[0]["points"] == 258
        assert rows[1]["points"] == 240
        assert rows[0]["race_points"]["R14"] == "20"
        assert [r["pos"] for r in rows] == list(range(1, 24))


class TestSessionResults:
    def test_race_result(self):
        r = parse_session_pdf(_read("sbk_race1.pdf"))
        assert r["session"].upper() == "RACE 1"
        assert r["date"] == "27.09.2026"
        assert r["time"] == "11:30"
        assert r["laps"] == 18
        rows = r["rows"]
        assert len(rows) == 15  # page 2 duplicates are dropped
        win = rows[0]
        assert win["pos"] == 1 and win["number"] == 28
        assert win["name"] == "Markus Reiterberger"
        assert win["bike"] == "BMW M 1000 RR"
        assert win["nation"] == "GER"
        assert win["points"] == 25
        assert win["best_time"] == "1:24.965"
        assert rows[1]["gap"] == "0.215"
        dnf = [x for x in rows if x["status"] == "DNF"]
        assert len(dnf) == 5
        assert any(x["number"] == "G4" for x in dnf)  # guest rider number

    def test_fastest_lap(self):
        r = parse_session_pdf(_read("sbk_race1.pdf"))
        assert r["fastest_lap"] == {
            "time": "1:24.726", "speed_kmh": 156.873, "number": 66, "name": "Florian Alt",
        }
        assert r["winning_margin"] == "0.215"
        assert "No jump start" in r["announcements"]

    def test_superpole(self):
        r = parse_session_pdf(_read("sbk_superpole2.pdf"))
        assert r["session"] == "Superpole 2"
        rows = r["rows"]
        assert len(rows) == 9
        assert rows[0]["name"] == "Markus Reiterberger"
        assert rows[0]["best_time"] == "1:24.198"
        assert rows[0]["laps"] == 8  # right-aligned number must not stick to the bike
        assert rows[0]["bike"] == "BMW M 1000 RR"

    def test_merged_qualifying(self):
        r = parse_session_pdf(_read("spb_qualifying.pdf"))
        rows = r["rows"]
        assert len(rows) == 18
        pole = rows[0]
        assert pole["name"] == "Ruben Bijman"
        assert pole["team"] == "Freudenberg RORA-PALIGO Racing"
        assert pole["q1"] == "1:31.614" and pole["q2"] == "1:31.228"
        assert rows[2]["number"] == "G88"


class TestGrid:
    def test_superbike_grid(self):
        rows = _parse_grid_pdf(_read("sbk_grid1.pdf"))
        assert len(rows) == 15
        assert [r["number"] for r in rows[:4]] == [28, 23, 14, 66]
        assert rows[0] == {"grid_pos": 1, "number": 28, "name": "Markus Reiterberger"}
        assert rows[-1]["name"] == "Milan Merckelbagh"

    def test_initial_first_name(self):
        rows = _parse_grid_pdf(_read("ssp_grid2.pdf"))
        assert len(rows) == 18
        names = [r["name"] for r in rows]
        assert "J. Ahrenkiel-Frellsen" in names
        assert rows[0]["name"] == "Dirk Geiger"


class TestFetching:
    @pytest.mark.asyncio
    async def test_404_returns_empty(self):
        parser = EuroMotoPdfParser(MagicMock())

        async def none(url):
            return None

        with patch.object(parser, "_fetch_bytes", side_effect=none):
            assert await parser.fetch_standings_url("https://x/y.pdf") == []
            assert await parser.fetch_session_url("https://x/y.pdf") is None

    @pytest.mark.asyncio
    async def test_cache_by_version(self):
        parser = EuroMotoPdfParser(MagicMock(), {})
        calls = []

        async def fetch(url):
            calls.append(url)
            return _read("sbk_superpole2.pdf")

        with patch.object(parser, "_fetch_bytes", side_effect=fetch):
            a = await parser.fetch_session_url("https://x/sp2.pdf", version=1)
            b = await parser.fetch_session_url("https://x/sp2.pdf", version=1)
            c = await parser.fetch_session_url("https://x/sp2.pdf", version=2)
        assert a == b == c
        assert len(calls) == 2  # version 1 cached, version 2 re-fetched
