"""Tests for get_nutrition_history and the nutrition chart."""

import json
from datetime import date, timedelta

import pytest

import charts
import db
import tools


@pytest.fixture(autouse=True)
def temp_db(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "test.db")
    db.init_db()


def _ago(n: int) -> str:
    return (date.today() - timedelta(days=n)).isoformat()


def test_returns_one_entry_per_day_oldest_first():
    h = tools.get_nutrition_history(7)
    assert [d["date"] for d in h["history"]] == [_ago(n) for n in range(6, -1, -1)]
    assert (h["from"], h["to"]) == (_ago(6), _ago(0))
    assert h["history"][-1]["in_progress"] and not h["history"][0]["in_progress"]


def test_sums_meals_per_day_and_marks_unlogged_days():
    tools.log_meal("breakfast", 400, 20, eaten_on=_ago(1))
    tools.log_meal("dinner", 800, 45.5, eaten_on=_ago(1))
    tools.log_meal("lunch", 600, 30)  # today
    by_date = {d["date"]: d for d in tools.get_nutrition_history(7)["history"]}
    assert (by_date[_ago(1)]["calories"], by_date[_ago(1)]["protein_g"]) == (1200, 65.5)
    assert by_date[_ago(0)]["calories"] == 600
    assert by_date[_ago(2)] | {"date": None, "weekday": None} == {
        "date": None, "weekday": None, "logged": False, "calories": 0, "protein_g": 0.0, "in_progress": False,
    }


def test_averages_skip_unlogged_days():
    tools.log_meal("a", 2000, 100, eaten_on=_ago(1))
    tools.log_meal("b", 3000, 150, eaten_on=_ago(3))
    s = tools.get_nutrition_history(7)["summary"]
    # 2 logged days out of 7: average is over the 2, not diluted by 5 zeros.
    assert (s["days_logged"], s["avg_calories"], s["avg_protein_g"]) == (2, 2500, 125)


def test_meals_outside_the_window_are_ignored():
    tools.log_meal("old", 9999, 999, eaten_on=_ago(7))  # 8th day back
    assert tools.get_nutrition_history(7)["summary"]["days_logged"] == 0
    assert tools.get_nutrition_history(30)["summary"]["days_logged"] == 1


def test_target_counts():
    tools.set_targets(calories=2500, protein_g=140)
    tools.log_meal("hit protein, under kcal", 2400, 150, eaten_on=_ago(1))
    tools.log_meal("missed protein, over kcal", 2800, 90, eaten_on=_ago(2))
    tools.log_meal("exactly on protein", 2000, 140, eaten_on=_ago(3))
    s = tools.get_nutrition_history(7)["summary"]
    assert s["days_protein_target_met"] == 2
    assert s["days_over_calorie_target"] == 1


def test_no_targets_gives_none_counts():
    tools.log_meal("x", 500, 20)
    s = tools.get_nutrition_history(7)["summary"]
    assert s["days_protein_target_met"] is None and s["days_over_calorie_target"] is None


def test_days_is_clamped():
    assert len(tools.get_nutrition_history(0)["history"]) == 1
    assert len(tools.get_nutrition_history(10_000)["history"]) == 365


def test_exposed_as_tool():
    tools.log_meal("x", 500, 20)
    out, is_error = tools.run_tool("get_nutrition_history", {"days": 7})
    assert not is_error and json.loads(out)["summary"]["days_logged"] == 1
    assert "get_nutrition_history" in {s["name"] for s in tools.TOOL_SCHEMAS}


@pytest.mark.parametrize("days", [7, 30])
def test_chart_builds_with_target_line(days):
    tools.set_targets(calories=2500, protein_g=140)
    tools.log_meal("x", 500, 20)
    h = tools.get_nutrition_history(days)
    spec = charts.nutrition_chart(h["history"], "protein_g", "Protein", "g", 140).to_dict()
    assert len(spec["layer"]) == 2  # bars + target rule
    assert "140 g" in spec["title"]["subtitle"]


def test_chart_without_target_has_bars_only():
    h = tools.get_nutrition_history(7)
    spec = charts.nutrition_chart(h["history"], "calories", "Calories", "kcal", None).to_dict()
    assert len(spec["layer"]) == 1


def test_chart_keeps_a_slot_for_unlogged_days():
    tools.log_meal("x", 500, 20)  # only today logged
    h = tools.get_nutrition_history(7)
    spec = charts.nutrition_chart(h["history"], "calories", "Calories", "kcal", None).to_dict()
    assert len(spec["layer"][0]["encoding"]["x"]["scale"]["domain"]) == 7
