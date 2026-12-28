"""Tests for one-off personal events. 2026-12-07 is a Monday."""

import json
from contextvars import copy_context
from datetime import datetime
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

import db
import demo
import tools

MONDAY = "2026-12-07"
EARLIER = datetime(2026, 12, 1, 9, 0, tzinfo=tools.UK)  # "now" is before the test days


@pytest.fixture(autouse=True)
def temp_db(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "test.db")
    monkeypatch.setattr(demo, "DEMO_DIR", tmp_path / "demo")
    db.init_db()


def _vevent(uid, start, end, summary):
    return f"BEGIN:VEVENT\nUID:{uid}\nDTSTART:{start}\nDTEND:{end}\nSUMMARY:{summary}\nEND:VEVENT\n"


def _calendar(*vevents):
    return "BEGIN:VCALENDAR\nVERSION:2.0\nPRODID:-//Test//EN\n" + "".join(vevents) + "END:VCALENDAR\n"


def test_add_event_shows_in_schedule_labelled_as_personal():
    r = tools.add_event("Dentist", MONDAY, "14:00", "15:00", "High St Dental")
    assert r == {"added": True, "id": r["id"], "date": MONDAY, "day": "Monday"}
    tools.add_class("CS260 lecture", "Monday", "10:00", "11:00")

    items = tools.get_schedule(MONDAY)["classes"]
    assert [i["source"] for i in items] == ["manual", "personal"]  # sorted by time
    dentist = items[1]
    assert dentist["title"] == "Dentist" and "module" not in dentist
    assert dentist["location"] == "High St Dental"


def test_event_is_only_on_its_own_date():
    tools.add_event("Dentist", MONDAY, "14:00", "15:00")
    assert tools.get_schedule("2026-12-14")["classes"] == []  # next Monday: one-off, not weekly


def test_times_are_validated_like_classes():
    r = tools.add_event("Gym", MONDAY, "9:00", "10:30")
    assert tools.get_schedule(MONDAY)["classes"][0]["start_time"] == "09:00"
    assert r["added"]
    for start, end in [("2pm", "15:00"), ("15:00", "14:00"), ("14:00", "14:00"), ("25:00", "26:00")]:
        out, is_error = tools.run_tool("add_event", {"title": "X", "date": MONDAY, "start_time": start, "end_time": end})
        assert is_error and "error" in json.loads(out)
    out, is_error = tools.run_tool("add_event", {"title": "X", "date": "someday", "start_time": "10:00", "end_time": "11:00"})
    assert is_error
    assert len(tools.get_schedule(MONDAY)["classes"]) == 1  # nothing bad was saved


def test_remove_event():
    event_id = tools.add_event("Dentist", MONDAY, "14:00", "15:00")["id"]
    assert tools.remove_event(event_id) == {"removed": True, "id": event_id}
    assert tools.get_schedule(MONDAY)["classes"] == []
    assert tools.remove_event(event_id)["removed"] is False


def test_remove_event_leaves_classes_with_the_same_id_alone():
    class_id = tools.add_class("CS260 lecture", "Monday", "10:00", "11:00")["id"]
    event_id = tools.add_event("Dentist", MONDAY, "14:00", "15:00")["id"]
    assert class_id == event_id == 1  # separate tables, so ids can clash
    tools.remove_event(event_id)
    assert [i["source"] for i in tools.get_schedule(MONDAY)["classes"]] == ["manual"]


def test_week_schedule_includes_events():
    today = datetime.now(tools.UK).date().isoformat()
    tools.add_event("Dentist", today, "14:00", "15:00")
    week = tools.get_week_schedule()
    assert [i["title"] for items in week.values() for i in items] == ["Dentist"]


def test_syncing_the_timetable_keeps_personal_events():
    tools.add_event("Dentist", MONDAY, "14:00", "15:00")
    ics = _calendar(_vevent("lec-1", "20261207T100000Z", "20261207T110000Z", "CS260 Algorithms CS260L"))
    tools.sync_timetable(ics, now=EARLIER)
    tools.sync_timetable(ics, now=EARLIER)  # a second sync deletes future events again
    items = tools.get_schedule(MONDAY)["classes"]
    assert [(i["source"], i["start_time"]) for i in items] == [("timetable", "10:00"), ("personal", "14:00")]


def test_find_free_time_plans_around_events():
    tools.add_class("CS260 lecture", "Monday", "10:00", "11:00")
    tools.add_event("Dentist", MONDAY, "14:00", "15:00")
    tools.add_event("Coffee", MONDAY, "14:30", "16:00")  # overlaps the dentist: merged
    day = tools.find_free_time(MONDAY, now=EARLIER)["days"][0]
    assert [(f["start"], f["end"]) for f in day["free"]] == [("08:00", "10:00"), ("11:00", "14:00"), ("16:00", "22:00")]
    assert day["busy"][1] == {"start": "14:00", "end": "15:00", "title": "Dentist", "source": "personal"}
    # A 3-hour gym slot can't be squeezed in around the dentist.
    long_gaps = tools.find_free_time(MONDAY, min_minutes=180, now=EARLIER)["days"][0]["free"]
    assert [(f["start"], f["end"]) for f in long_gaps] == [("11:00", "14:00"), ("16:00", "22:00")]


def test_demo_visitors_have_separate_events():
    def as_visitor(name, func, *args):
        def run():
            demo.open_session(name)
            return func(*args)
        return copy_context().run(run)

    def titles():
        return [i.get("title") for i in tools.get_schedule(MONDAY)["classes"] if i["source"] == "personal"]

    tools.add_event("Owner's dentist", MONDAY, "09:00", "10:00")
    as_visitor("a", tools.add_event, "Visitor A's interview", MONDAY, "14:00", "15:00")

    assert as_visitor("a", titles) == ["Visitor A's interview"]
    assert as_visitor("b", titles) == []
    assert titles() == ["Owner's dentist"]


def test_app_sidebar_labels_personal_events(monkeypatch):
    monkeypatch.setenv("DEMO_MODE", "0")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test")
    today = datetime.now(tools.UK).date().isoformat()
    tools.add_event("Dentist", today, "23:00", "23:30")
    at = AppTest.from_file(str(Path(__file__).parent.parent / "app.py"), default_timeout=30).run()
    assert not at.exception
    assert any("📌" in m.value and "*Dentist* (personal)" in m.value for m in at.sidebar.markdown)
