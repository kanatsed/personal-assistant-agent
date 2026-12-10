"""Tests for find_free_time. 2026-12-07 is a Monday."""

import json
from datetime import datetime

import pytest

import db
import tools

MONDAY = "2026-12-07"
EARLIER = datetime(2026, 12, 1, 9, 0, tzinfo=tools.UK)  # "now" is before the test days


@pytest.fixture(autouse=True)
def temp_db(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "test.db")
    db.init_db()


def _free(now=EARLIER, **kwargs):
    """Free slots on Monday as (start, end) pairs."""
    result = tools.find_free_time(MONDAY, now=now, **kwargs)
    return [(f["start"], f["end"]) for f in result["days"][0]["free"]]


def test_day_without_classes_is_one_slot():
    assert _free() == [("08:00", "22:00")]


def test_gaps_around_classes():
    tools.add_class("A", "Monday", "10:00", "11:00")
    tools.add_class("B", "Monday", "14:00", "16:00")
    assert _free() == [("08:00", "10:00"), ("11:00", "14:00"), ("16:00", "22:00")]


def test_overlapping_and_back_to_back_classes_are_merged():
    tools.add_class("Long", "Monday", "10:00", "13:00")
    tools.add_class("Inside", "Monday", "11:00", "12:00")  # must not free up 12:00-13:00
    tools.add_class("Next", "Monday", "13:00", "14:00")
    assert _free() == [("08:00", "10:00"), ("14:00", "22:00")]


def test_short_gaps_are_dropped():
    tools.add_class("A", "Monday", "08:00", "10:00")
    tools.add_class("B", "Monday", "11:00", "20:00")
    assert _free(min_minutes=60) == [("10:00", "11:00"), ("20:00", "22:00")]
    assert _free(min_minutes=90) == [("20:00", "22:00")]


def test_classes_outside_the_window():
    tools.add_class("Early", "Monday", "07:00", "09:30")  # runs into the window
    tools.add_class("Late", "Monday", "21:00", "23:00")   # runs out of it
    tools.add_class("Night", "Monday", "23:00", "23:30")  # entirely after it
    assert _free() == [("09:30", "21:00")]


def test_today_excludes_time_already_passed():
    tools.add_class("A", "Monday", "14:00", "15:00")
    now = datetime(2026, 12, 7, 12, 7, tzinfo=tools.UK)
    assert _free(now=now) == [("12:10", "14:00"), ("15:00", "22:00")]  # rounded up to 5 min
    late = datetime(2026, 12, 7, 22, 30, tzinfo=tools.UK)
    assert _free(now=late) == []


def test_multiple_days_use_each_days_own_classes():
    tools.add_class("Mon", "Monday", "08:00", "21:00")
    tools.add_class("Tue", "Tuesday", "08:00", "12:00")
    result = tools.find_free_time(MONDAY, days=2, now=EARLIER)
    assert [(d["day"], d["free"][0]["start"]) for d in result["days"]] == [("Monday", "21:00"), ("Tuesday", "12:00")]


def test_includes_synced_timetable_events():
    with db.get_conn() as conn:
        conn.execute(
            "INSERT INTO events VALUES ('u1', '2026-12-07T09:00', '2026-12-07T10:00', 'CS260 Algorithms', 'lecture', NULL)"
        )
    assert _free() == [("08:00", "09:00"), ("10:00", "22:00")]


def test_bad_input_is_returned_as_tool_error():
    for args in ({"day_start": "22:00", "day_end": "08:00"}, {"day_start": "8am"}, {"day": "someday"}):
        out, is_error = tools.run_tool("find_free_time", args)
        assert is_error and "error" in json.loads(out)


def test_every_schema_has_a_function():
    assert {s["name"] for s in tools.TOOL_SCHEMAS} == set(tools.TOOL_FUNCTIONS)
