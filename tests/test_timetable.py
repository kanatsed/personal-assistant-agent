"""Tests for the .ics timetable import, using a small made-up calendar."""

import urllib.request
from datetime import date

import pytest

import db
import tools

# Shaped like a Tabula export: one VEVENT per session, times in UTC.
SAMPLE_ICS = """BEGIN:VCALENDAR
VERSION:2.0
PRODID:-//Test//EN
BEGIN:VEVENT
UID:summer-lecture
DTSTART;VALUE=DATE-TIME:20261005T120000Z
DTEND;VALUE=DATE-TIME:20261005T130000Z
SUMMARY:CS258 Database Systems CS258L {2-10}
LOCATION:L3 (2nd Floor)
END:VEVENT
BEGIN:VEVENT
UID:winter-seminar
DTSTART;VALUE=DATE-TIME:20261207T090000Z
DTEND;VALUE=DATE-TIME:20261207T100000Z
SUMMARY:CS267 Linear Algebra and Calculus CS267S {16\\,17\\,20}
LOCATION:MS.04\\, Zeeman
END:VEVENT
BEGIN:VEVENT
UID:cancelled
DTSTART;VALUE=DATE-TIME:20261207T140000Z
DTEND;VALUE=DATE-TIME:20261207T150000Z
SUMMARY:CS260 Algorithms CS260L
STATUS:CANCELLED
END:VEVENT
BEGIN:VEVENT
UID:all-day
DTSTART;VALUE=DATE:20261208
SUMMARY:Reading week
END:VEVENT
END:VCALENDAR
"""


@pytest.fixture(autouse=True)
def temp_db(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "test.db")
    db.init_db()


def test_parse_converts_utc_to_uk_time():
    sessions = {s["uid"]: s for s in tools.parse_ics(SAMPLE_ICS)}
    # October is BST (UTC+1): 12:00Z is 13:00 in the UK.
    assert sessions["summer-lecture"]["start_time"] == "13:00"
    assert sessions["summer-lecture"]["end_time"] == "14:00"
    # December is GMT: no shift.
    assert sessions["winter-seminar"]["start_time"] == "09:00"
    assert sessions["winter-seminar"]["on_date"] == "2026-12-07"


def test_parse_skips_cancelled_and_all_day():
    assert {s["uid"] for s in tools.parse_ics(SAMPLE_ICS)} == {"summer-lecture", "winter-seminar"}


def test_parse_cleans_titles_and_locations():
    sessions = {s["uid"]: s for s in tools.parse_ics(SAMPLE_ICS)}
    assert sessions["summer-lecture"]["module"] == "CS258 Database Systems lecture"
    assert sessions["winter-seminar"]["module"] == "CS267 Linear Algebra and Calculus seminar"
    assert sessions["winter-seminar"]["location"] == "MS.04, Zeeman"


def test_import_then_get_schedule_merges_manual_classes():
    tools.import_timetable(SAMPLE_ICS)
    tools.add_class("Gym", "Monday", "07:00", "08:00")  # 2026-12-07 is a Monday
    s = tools.get_schedule("2026-12-07")
    assert [(c["module"], c["source"]) for c in s["classes"]] == [
        ("Gym", "manual"),
        ("CS267 Linear Algebra and Calculus seminar", "timetable"),
    ]
    # Imported sessions only appear on their own date, not every Monday.
    assert [c["module"] for c in tools.get_schedule("2026-12-14")["classes"]] == ["Gym"]


def test_reimport_replaces_instead_of_duplicating():
    tools.import_timetable(SAMPLE_ICS)
    result = tools.import_timetable(SAMPLE_ICS)
    assert result == {"imported": 2, "from": "2026-10-05", "to": "2026-12-07"}
    assert len(tools.get_schedule("2026-12-07")["classes"]) == 1
    assert tools.timetable_imported_at() is not None


def test_empty_calendar_keeps_existing_timetable():
    tools.import_timetable(SAMPLE_ICS)
    empty = "BEGIN:VCALENDAR\nVERSION:2.0\nPRODID:-//Test//EN\nEND:VCALENDAR\n"
    with pytest.raises(ValueError):
        tools.import_timetable(empty)
    assert len(tools.get_schedule("2026-12-07")["classes"]) == 1


def test_download_error_does_not_leak_url(monkeypatch):
    secret = "https://example.invalid/calendar?token=SECRET123"
    monkeypatch.setenv("TIMETABLE_ICS_URL", f" {secret}")

    def fail(*args, **kwargs):
        raise OSError(f"could not open {secret}")

    monkeypatch.setattr(urllib.request, "urlopen", fail)
    out, is_error = tools.run_tool("import_timetable", {})
    assert is_error and "SECRET123" not in out


def test_missing_url_gives_clear_error(monkeypatch):
    monkeypatch.delenv("TIMETABLE_ICS_URL", raising=False)
    with pytest.raises(ValueError, match="TIMETABLE_ICS_URL"):
        tools.import_timetable()


def test_weekday_name_means_next_occurrence():
    for i, name in enumerate(tools.DAYS):
        d = tools._resolve_day(name)
        assert d.weekday() == i
        assert 0 <= (d - date.today()).days < 7
