"""Tests for the .ics timetable sync, using tests/sample_timetable.ics."""

import urllib.request
from datetime import date, datetime
from pathlib import Path

import pytest

import db
import tools

SAMPLE_ICS = (Path(__file__).parent / "sample_timetable.ics").read_bytes()
BEFORE_ALL = datetime(2026, 9, 1, tzinfo=tools.UK)  # every sample event is in the future


@pytest.fixture(autouse=True)
def temp_db(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "test.db")
    db.init_db()


def _events() -> list[dict]:
    with db.get_conn() as conn:
        return [dict(r) for r in conn.execute("SELECT * FROM events ORDER BY start_at")]


def _calendar(*vevents: str) -> str:
    return "BEGIN:VCALENDAR\nVERSION:2.0\nPRODID:-//Test//EN\n" + "".join(vevents) + "END:VCALENDAR\n"


def _vevent(uid: str, start: str, end: str, summary: str) -> str:
    return f"BEGIN:VEVENT\nUID:{uid}\nDTSTART:{start}\nDTEND:{end}\nSUMMARY:{summary}\nEND:VEVENT\n"


# ---------- parsing ----------

def test_parse_converts_utc_to_uk_time():
    events = {e["uid"]: e for e in tools.parse_ics(SAMPLE_ICS)}
    # October is BST (UTC+1): 12:00Z is 13:00 in the UK.
    assert events["summer-lecture"]["start_at"] == "2026-10-05T13:00"
    assert events["summer-lecture"]["end_at"] == "2026-10-05T14:00"
    # December is GMT: no shift.
    assert events["winter-seminar"]["start_at"] == "2026-12-07T09:00"


def test_parse_skips_cancelled_and_all_day():
    uids = {e["uid"] for e in tools.parse_ics(SAMPLE_ICS)}
    assert uids == {"summer-lecture", "winter-seminar", "winter-lab", "no-type"}


def test_parse_splits_module_and_type():
    events = {e["uid"]: e for e in tools.parse_ics(SAMPLE_ICS)}
    assert (events["summer-lecture"]["module"], events["summer-lecture"]["type"]) == ("CS258 Database Systems", "lecture")
    assert (events["winter-seminar"]["module"], events["winter-seminar"]["type"]) == ("CS267 Linear Algebra and Calculus", "seminar")
    assert events["winter-lab"]["type"] == "lab"
    assert (events["no-type"]["module"], events["no-type"]["type"]) == ("Pastoral meeting", None)
    assert events["winter-seminar"]["location"] == "MS.04, Zeeman"  # escaped comma


# ---------- syncing ----------

def test_sync_twice_does_not_duplicate():
    tools.sync_timetable(SAMPLE_ICS, now=BEFORE_ALL)
    result = tools.sync_timetable(SAMPLE_ICS, now=BEFORE_ALL)
    assert result == {"upcoming": 4, "replaced": 4, "past_added": 0}
    assert len(_events()) == 4
    assert tools.timetable_synced_at() is not None


def test_sync_replaces_future_events_and_keeps_past_ones():
    tools.sync_timetable(SAMPLE_ICS, now=BEFORE_ALL)
    # Later the feed changes: the Monday seminar moves to 11:00 and the
    # Tuesday events disappear. The October lecture is now in the past.
    changed = _calendar(
        _vevent("winter-seminar", "20261207T110000Z", "20261207T120000Z", "CS267 Linear Algebra and Calculus CS267S"),
    )
    tools.sync_timetable(changed, now=datetime(2026, 12, 1, tzinfo=tools.UK))
    assert [(e["uid"], e["start_at"]) for e in _events()] == [
        ("summer-lecture", "2026-10-05T13:00"),  # past: kept as history
        ("winter-seminar", "2026-12-07T11:00"),  # future: updated
    ]


def test_first_sync_stores_past_events_but_never_changes_them():
    first = tools.sync_timetable(SAMPLE_ICS, now=datetime(2026, 11, 1, tzinfo=tools.UK))
    assert first == {"upcoming": 3, "replaced": 0, "past_added": 1}
    # The feed later edits a past event: our history keeps the original.
    edited = _calendar(_vevent("summer-lecture", "20261005T150000Z", "20261005T160000Z", "Moved"))
    again = tools.sync_timetable(edited, now=datetime(2026, 11, 1, tzinfo=tools.UK))
    assert again["past_added"] == 0
    assert _events()[0]["start_at"] == "2026-10-05T13:00"


def test_empty_calendar_keeps_existing_timetable():
    tools.sync_timetable(SAMPLE_ICS, now=BEFORE_ALL)
    with pytest.raises(ValueError):
        tools.sync_timetable(_calendar(), now=BEFORE_ALL)
    assert len(_events()) == 4


# ---------- get_schedule ----------

def test_get_schedule_reads_events_by_date():
    tools.sync_timetable(SAMPLE_ICS, now=BEFORE_ALL)
    s = tools.get_schedule("2026-12-08")
    assert s["day"] == "Tuesday"
    assert [(c["start_time"], c["module"], c["type"]) for c in s["classes"]] == [
        ("11:00", "Pastoral meeting", None),
        ("14:00", "CS241 Operating Systems and Computer Networks", "lab"),
    ]
    assert s["classes"][1]["end_time"] == "16:00"


def test_get_schedule_merges_manual_weekly_classes():
    tools.sync_timetable(SAMPLE_ICS, now=BEFORE_ALL)
    tools.add_class("Gym", "Monday", "07:00", "08:00")  # 2026-12-07 is a Monday
    assert [c["source"] for c in tools.get_schedule("2026-12-07")["classes"]] == ["manual", "timetable"]
    # Timetable events only appear on their own date, not every Monday.
    assert [c["module"] for c in tools.get_schedule("2026-12-14")["classes"]] == ["Gym"]


def test_weekday_name_means_next_occurrence():
    for i, name in enumerate(tools.DAYS):
        d = tools._resolve_day(name)
        assert d.weekday() == i
        assert 0 <= (d - date.today()).days < 7


# ---------- downloading ----------

def test_download_error_does_not_leak_url(monkeypatch):
    secret = "https://example.invalid/calendar?token=SECRET123"
    monkeypatch.setenv("TIMETABLE_ICS_URL", f" {secret}")

    def fail(*args, **kwargs):
        raise OSError(f"could not open {secret}")

    monkeypatch.setattr(urllib.request, "urlopen", fail)
    out, is_error = tools.run_tool("sync_timetable", {})
    assert is_error and "SECRET123" not in out


def test_missing_url_gives_clear_error(monkeypatch):
    monkeypatch.delenv("TIMETABLE_ICS_URL", raising=False)
    with pytest.raises(ValueError, match="TIMETABLE_ICS_URL"):
        tools.sync_timetable()
