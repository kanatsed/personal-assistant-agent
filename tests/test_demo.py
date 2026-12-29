"""Tests for the public demo: visitors are isolated and usage is limited."""

from contextvars import copy_context
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

import db
import demo
import tools

APP = str(Path(__file__).parent.parent / "app.py")


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "real.db")
    monkeypatch.setattr(demo, "DEMO_DIR", tmp_path / "demo")
    monkeypatch.setattr(demo, "_usage", {"day": None, "count": 0})
    monkeypatch.setenv("DEMO_MODE", "1")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test")


def as_visitor(name, func, *args):
    """Run func the way Streamlit would for one visitor (own thread context)."""
    def run():
        demo.open_session(name)
        return func(*args)
    return copy_context().run(run)


def test_demo_is_the_default_without_a_local_env_file(tmp_path, monkeypatch):
    monkeypatch.setattr(demo, "__file__", str(tmp_path / "demo.py"))
    monkeypatch.delenv("DEMO_MODE")
    assert demo.is_demo()
    (tmp_path / ".env").touch()
    assert not demo.is_demo()
    monkeypatch.setenv("DEMO_MODE", "1")
    assert demo.is_demo()


def test_visitors_cannot_see_each_other_or_the_real_data():
    db.init_db()
    tools.log_meal("real meal", 111, 1)
    as_visitor("a", tools.log_meal, "visitor A's meal", 222, 2)

    def meals():
        return [m["description"] for m in tools.get_daily_nutrition()["meals"]]

    assert "visitor A's meal" in as_visitor("a", meals)
    assert not {"visitor A's meal", "real meal"} & set(as_visitor("b", meals))
    assert meals() == ["real meal"]


def test_sample_data_fills_the_charts_and_timetable():
    summary = as_visitor("a", tools.get_nutrition_history, 30)["summary"]
    assert summary["days_logged"] == 26
    assert 0 < summary["days_protein_target_met"] < 26
    week = as_visitor("a", tools.get_week_schedule).values()
    assert sum(len(c) for c in week) == len(demo.CLASSES) + len(demo.PERSONAL_EVENTS)
    assert [i["title"] for items in week for i in items if i["source"] == "personal"] == ["Dentist"]


def test_visitors_cannot_load_the_real_timetable(monkeypatch):
    monkeypatch.setenv("TIMETABLE_ICS_URL", "https://example.invalid/private")
    out, is_error = as_visitor("a", tools.run_tool, "sync_timetable", {})
    assert is_error and "turned off in the demo" in out


def test_limits(monkeypatch):
    assert "demo limit" in demo.claim_message(demo.SESSION_LIMIT)
    monkeypatch.setattr(demo, "DAILY_LIMIT", 2)
    assert [demo.claim_message(0) is None for _ in range(3)] == [True, True, False]


def test_app_runs_as_a_demo_without_touching_the_real_database():
    at = AppTest.from_file(APP, default_timeout=30).run()
    assert not at.exception
    assert "Demo with made-up data" in at.info[0].value
    assert "Sync timetable" not in [b.label for b in at.button]
    assert not db.DB_PATH.exists()


def test_app_stops_at_the_limit_even_after_clearing_the_chat():
    at = AppTest.from_file(APP, default_timeout=30).run()
    at.session_state["demo_used"] = demo.SESSION_LIMIT
    next(b for b in at.button if b.label == "Clear chat").click().run()
    next(b for b in at.button if b.label == demo.EXAMPLES[0]).click().run()
    assert "demo limit" in at.warning[0].value
    assert not at.chat_message
