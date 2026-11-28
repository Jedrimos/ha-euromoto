"""Auto-discovery of result files from the real scan.php tree (trimmed fixture)."""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from custom_components.euromoto.results_index import (
    ResultsIndexClient,
    _version_rank,
    build_index,
    class_for_name,
    file_url,
)

TREE = json.loads((Path(__file__).parent / "fixtures" / "scan_2026.json").read_text())


@pytest.fixture(scope="module")
def idx():
    return build_index(TREE)


def test_seasons_and_events(idx):
    assert idx.seasons() == [2026]
    evs = idx.events[2026]
    assert [e.round for e in evs] == [1, 2, 3, 4, 5, 6, 7]
    assert evs[0].track == "Sachsenring"
    assert evs[0].date_start == datetime(2026, 5, 8)
    assert evs[1].track == "Brno" and evs[1].date_start == datetime(2026, 5, 28)
    assert evs[-1].track == "Hockenheimring" and evs[-1].date_end == datetime(2026, 9, 27)


def test_other_series_ignored(idx):
    # DLC (endurance cup) is in the fixture but must not show up
    assert all("DLC" not in e.path for e in idx.events[2026])


def test_only_championship_classes(idx):
    for ev in idx.events[2026]:
        assert set(ev.sessions) <= {"Superbike", "Supersport", "Sportbike"}
        assert {"Superbike", "Supersport", "Sportbike"} <= set(ev.sessions)


def test_sessions_found(idx):
    sbk = idx.events[2026][-1].sessions["Superbike"]
    assert sbk["race1"].endswith("_Race1_Result.pdf")
    assert sbk["grid1"].endswith("_Race1_StartingGrid.pdf")  # not "Reduced"
    assert "superpole2" in sbk
    spb = idx.events[2026][-1].sessions["Sportbike"]
    assert "MergeQualify" in spb["qualifying"]


def test_amended_version_preferred(idx):
    # Superpole 2 at Hockenheim exists as original + "-amended"
    sp2 = idx.events[2026][-1].sessions["Superbike"]["superpole2"]
    assert "amended" in sp2


def test_standings_files(idx):
    st = idx.standings[2026]
    assert set(st) == {"Superbike", "Supersport", "Sportbike"}
    assert st["Superbike"].endswith("EURO MOTO_SUPERBIKE.pdf")
    assert "Marken" not in st["Superbike"]  # manufacturer table excluded
    assert idx.sizes[st["Superbike"]] > 0


def test_latest_event_with(idx):
    ev = idx.latest_event_with(2026, "Superbike", ("race1",))
    assert ev.round == 7
    assert idx.latest_event_with(2027, "Superbike", ("race1",)) is None


def test_idm_2027_naming_is_recognised():
    tree = {"name": "Results", "type": "folder", "path": "Results", "hashload": "x", "items": [
        {"name": "Official results", "type": "folder", "path": "Results/Official results", "items": [
            {"name": "01 IDM", "type": "folder", "path": "Results/Official results/01 IDM", "items": [
                {"name": "2027", "type": "folder", "path": "Results/Official results/01 IDM/2027", "items": [
                    {"name": "IDM-01 Oschersleben (14.05.-16.05.2027)", "type": "folder",
                     "path": "R/IDM-01", "items": [
                        {"name": "IDM SUPERBIKE", "type": "folder", "path": "R/IDM-01/SBK", "items": [
                            {"name": "2027-05-16_IDM_SUPERBIKE_Race1_Result.pdf", "type": "file",
                             "path": "R/IDM-01/SBK/2027-05-16_IDM_SUPERBIKE_Race1_Result.pdf", "size": 1},
                        ]},
                        {"name": "Pro Superstock Cup", "type": "folder", "path": "R/IDM-01/PSC", "items": []},
                    ]},
                ]},
            ]},
        ]},
        {"name": "Championship scores", "type": "folder", "path": "Results/Championship scores", "items": [
            {"name": "2027", "type": "folder", "path": "Results/Championship scores/2027", "items": [
                {"name": "01 IDM", "type": "folder", "path": "CS/2027/01 IDM", "items": [
                    {"name": "Punktestände IDM_SUPERBIKE.pdf", "type": "file",
                     "path": "CS/2027/01 IDM/Punktestände IDM_SUPERBIKE.pdf", "size": 5},
                ]},
            ]},
        ]},
    ]}
    idx = build_index(tree)
    assert idx.events[2027][0].track == "Oschersleben"
    assert "race1" in idx.events[2027][0].sessions["Superbike"]
    assert idx.standings[2027]["Superbike"].endswith("IDM_SUPERBIKE.pdf")


def test_helpers():
    assert class_for_name("EURO MOTO SUPERSPORT") == "Supersport"
    assert class_for_name("Kawasaki ZX6-R Cup") is None
    assert _version_rank("x_Result - amended - final.pdf") > _version_rank("x_Result_amended.2.pdf")
    assert _version_rank("x_Result_amended.2.pdf") > _version_rank("x_Result_amended.pdf")
    assert file_url("Results/a b/ä.pdf") == "https://results.bike-promotion.com/Results/a%20b/%C3%A4.pdf"


class _Resp:
    def __init__(self, body: str):
        self._body = body

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    def raise_for_status(self):
        pass

    async def text(self):
        return self._body


@pytest.mark.asyncio
async def test_client_reuses_index_when_unchanged():
    client = ResultsIndexClient()
    session = MagicMock()
    session.get = MagicMock(return_value=_Resp(json.dumps(TREE)))
    first = await client.async_refresh(session)
    assert first is not None and first.events
    # Server answers with an empty body when the hash is unchanged
    session.get = MagicMock(return_value=_Resp(""))
    second = await client.async_refresh(session)
    assert second is first
    assert session.get.call_args.kwargs["params"]["hashload"] == first.hashload


@pytest.mark.asyncio
async def test_client_counts_failures():
    client = ResultsIndexClient()
    session = MagicMock()
    session.get = MagicMock(side_effect=OSError("down"))
    await client.async_refresh(session)
    await client.async_refresh(session)
    assert client.consecutive_failures == 2
    assert "down" in client.last_error
