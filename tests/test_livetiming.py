"""Live timing message parsing (protocol from livetiming.raceresults.de stable.js)."""
from __future__ import annotations

from custom_components.euromoto.livetiming import (
    LiveTimingState,
    channel_port,
    parse_result_message,
    pick_channel,
    us_to_laptime,
)

MSG = {
    "Details": {
        "flag": "green", "runname": "Race 1", "groupname": "IDM SUPERBIKE",
        "eventname": "IDM Oschersleben", "trackname": "Oschersleben", "timeofday": "14:05:10",
        "laps": "5", "lapstogo": "13", "bestlaptime": "1:25.001", "bestlapby": "28",
    },
    "Results": [
        {"position": "2", "no": "23", "firstname": "Marcel", "lastname": "SCHRÖTTER",
         "class": "SBK", "gap": "0.215", "lasttime": "1:25.400", "besttime": "1:25.100",
         "section0": "30.1", "section1": "28.2"},
        {"position": "1", "no": "28", "fullname": "Markus REITERBERGER", "class": "SBK",
         "lasttime": "1:25.200", "besttime": "1:25.001", "laps": "5"},
        {"position": "DNF", "no": "44", "fullname": "Kevin ORGIS"},
    ],
    "Announcements": [
        {"time": "14:01", "text": "No jump start"},
        {"time": "14:04", "text": "#44 crash - rider ok"},
    ],
}


def test_parse_result():
    st = LiveTimingState()
    parse_result_message(MSG, st)
    assert st.session.flag == "green"
    assert st.session.name == "Race 1"
    assert st.session.group == "IDM SUPERBIKE"
    assert st.session.laps_to_go == "13"
    assert [r.number for r in st.rows] == ["28", "23", "44"]
    assert st.rows[0].name == "Markus REITERBERGER"
    assert st.rows[1].name == "Marcel SCHRÖTTER"
    assert st.rows[1].sectors == ["30.1", "28.2"]
    assert st.rows[2].status == "out"
    # newest announcement first, rider resolved from the leaderboard
    assert st.incidents[0].kind == "crash"
    assert st.incidents[0].number == "44"
    assert st.incidents[0].rider == "Kevin ORGIS"


def test_unknown_flag_kept():
    st = LiveTimingState()
    parse_result_message({"Details": {"flag": "chequered"}}, st)
    assert st.session.flag == "chequered"
    parse_result_message({"Details": {}}, st)
    assert st.session.flag == "unknown"


def test_channel_port():
    assert channel_port("c1") == 8005
    assert channel_port("c3") == 8015


def test_pick_channel_prefers_running_championship():
    channels = {
        "c1": {"eventname": "DLC Bördesprint", "flag": "green"},
        "c2": {"eventname": "IDM Oschersleben", "flag": "stop"},
        "c3": {"eventname": "IDM Oschersleben", "groupname": "IDM SUPERBIKE", "flag": "green"},
    }
    assert pick_channel(channels, "c1") == "c3"
    assert pick_channel({"c1": {"eventname": "DLC"}}, "c9") == "c9"


def test_laptime_passthrough():
    assert us_to_laptime("1:25.001") == "1:25.001"
    assert us_to_laptime(85_001_000) == "1:25.001"
    assert us_to_laptime(0) == ""
