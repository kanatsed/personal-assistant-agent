import json
from datetime import date

import pytest

import db
import tools


@pytest.fixture(autouse=True)
def temp_db(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "test.db")
    db.init_db()


def test_log_meal_and_totals():
    tools.log_meal("chicken wrap", 450, 30)
    tools.log_meal("protein shake", 200, 25)
    n = tools.get_daily_nutrition()
    assert n["totals"] == {"calories": 650, "protein_g": 55.0}
    assert len(n["meals"]) == 2


def test_targets_and_remaining():
    tools.set_targets(calories=2500, protein_g=150)
    tools.log_meal("pasta", 700, 25)
    n = tools.get_daily_nutrition()
    assert n["remaining"] == {"calories": 1800, "protein_g": 125.0}


def test_meals_on_other_days_not_counted():
    tools.log_meal("old meal", 999, 50, eaten_on="2020-01-01")
    assert tools.get_daily_nutrition()["totals"]["calories"] == 0


def test_delete_meal():
    meal_id = tools.log_meal("toast", 200, 6)["id"]
    assert tools.delete_meal(meal_id)["deleted"]
    assert tools.get_daily_nutrition()["meals"] == []


def test_schedule_sorted_by_time():
    tools.add_class("CS260 lecture", "monday", "14:00", "15:00", "MS.02")
    tools.add_class("CS118 lab", "Monday", "09:00", "11:00")
    classes = tools.get_schedule("Monday")["classes"]
    assert [c["module"] for c in classes] == ["CS118 lab", "CS260 lecture"]


def test_schedule_today():
    today = tools.DAYS[date.today().weekday()]
    tools.add_class("Today's class", today, "10:00", "11:00")
    assert tools.get_schedule("today")["day"] == today
    assert len(tools.get_schedule()["classes"]) == 1


def test_add_class_rejects_non_24h_time():
    with pytest.raises(ValueError, match="valid 24-hour time"):
        tools.add_class("Seminar", "Tuesday", "9am", "10:00")
    assert tools.get_schedule("Tuesday")["classes"] == []  # nothing saved


def test_add_class_zero_pads_time():
    tools.add_class("Lecture", "Tuesday", "10:00", "11:00")
    tools.add_class("Seminar", "Tuesday", "9:00", "9:50")
    classes = tools.get_schedule("Tuesday")["classes"]
    assert [(c["start_time"], c["end_time"]) for c in classes] == [("09:00", "09:50"), ("10:00", "11:00")]


@pytest.mark.parametrize("start, end", [("15:00", "14:00"), ("14:00", "14:00")])
def test_add_class_rejects_end_not_after_start(start, end):
    with pytest.raises(ValueError, match="must be after"):
        tools.add_class("Lab", "Wednesday", start, end)
    assert tools.get_schedule("Wednesday")["classes"] == []


def test_run_tool_errors_are_returned_not_raised():
    out, is_error = tools.run_tool("log_meal", {"description": "x", "calories": 1, "protein_g": 1, "eaten_on": "not-a-date"})
    assert is_error and "error" in json.loads(out)
    out, is_error = tools.run_tool("nope", {})
    assert is_error
