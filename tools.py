"""Tools the agent can call.

Each tool is a plain Python function plus a JSON schema in TOOL_SCHEMAS
describing it to the model. run_tool() dispatches by name.
"""

import json
from datetime import date, timedelta

from db import get_conn

DAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]


# ---------- helpers ----------

def _resolve_date(value: str | None) -> str:
    """Turn 'today' / 'yesterday' / None / YYYY-MM-DD into YYYY-MM-DD."""
    if not value or value.lower() == "today":
        return date.today().isoformat()
    if value.lower() == "yesterday":
        return (date.today() - timedelta(days=1)).isoformat()
    return date.fromisoformat(value).isoformat()  # raises if invalid


def _resolve_weekday(value: str | None) -> str:
    """Turn 'today' / 'tomorrow' / weekday name / YYYY-MM-DD into a weekday name."""
    if not value or value.lower() == "today":
        return DAYS[date.today().weekday()]
    if value.lower() == "tomorrow":
        return DAYS[(date.today() + timedelta(days=1)).weekday()]
    for d in DAYS:
        if d.lower() == value.lower():
            return d
    return DAYS[date.fromisoformat(value).weekday()]


# ---------- nutrition ----------

def log_meal(description: str, calories: int, protein_g: float, eaten_on: str | None = None) -> dict:
    day = _resolve_date(eaten_on)
    with get_conn() as conn:
        cur = conn.execute(
            "INSERT INTO meals (eaten_on, description, calories, protein_g) VALUES (?, ?, ?, ?)",
            (day, description, int(calories), float(protein_g)),
        )
        meal_id = cur.lastrowid
    return {"logged": True, "id": meal_id, "date": day, **get_daily_nutrition(day)["totals"]}


def delete_meal(meal_id: int) -> dict:
    with get_conn() as conn:
        cur = conn.execute("DELETE FROM meals WHERE id = ?", (meal_id,))
    return {"deleted": cur.rowcount > 0, "id": meal_id}


def get_targets() -> dict:
    with get_conn() as conn:
        rows = conn.execute("SELECT key, value FROM settings").fetchall()
    s = {r["key"]: r["value"] for r in rows}
    return {
        "calories": int(s["calorie_target"]) if "calorie_target" in s else None,
        "protein_g": float(s["protein_target"]) if "protein_target" in s else None,
    }


def set_targets(calories: int | None = None, protein_g: float | None = None) -> dict:
    with get_conn() as conn:
        if calories is not None:
            conn.execute("INSERT OR REPLACE INTO settings VALUES ('calorie_target', ?)", (str(int(calories)),))
        if protein_g is not None:
            conn.execute("INSERT OR REPLACE INTO settings VALUES ('protein_target', ?)", (str(float(protein_g)),))
    return {"targets": get_targets()}


def get_daily_nutrition(day: str | None = None) -> dict:
    day = _resolve_date(day)
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT id, description, calories, protein_g FROM meals WHERE eaten_on = ? ORDER BY id",
            (day,),
        ).fetchall()
    meals = [dict(r) for r in rows]
    totals = {
        "calories": sum(m["calories"] for m in meals),
        "protein_g": round(sum(m["protein_g"] for m in meals), 1),
    }
    targets = get_targets()
    remaining = {
        k: (round(targets[k] - totals[k], 1) if targets[k] is not None else None)
        for k in totals
    }
    return {"date": day, "meals": meals, "totals": totals, "targets": targets, "remaining": remaining}


# ---------- schedule ----------

def add_class(module: str, day: str, start_time: str, end_time: str, location: str | None = None) -> dict:
    weekday = _resolve_weekday(day)
    with get_conn() as conn:
        cur = conn.execute(
            "INSERT INTO classes (day, start_time, end_time, module, location) VALUES (?, ?, ?, ?, ?)",
            (weekday, start_time, end_time, module, location),
        )
    return {"added": True, "id": cur.lastrowid, "day": weekday}


def remove_class(class_id: int) -> dict:
    with get_conn() as conn:
        cur = conn.execute("DELETE FROM classes WHERE id = ?", (class_id,))
    return {"removed": cur.rowcount > 0, "id": class_id}


def get_schedule(day: str | None = None) -> dict:
    weekday = _resolve_weekday(day)
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT id, start_time, end_time, module, location FROM classes WHERE day = ? ORDER BY start_time",
            (weekday,),
        ).fetchall()
    return {"day": weekday, "classes": [dict(r) for r in rows]}


def get_week_schedule() -> dict:
    return {d: get_schedule(d)["classes"] for d in DAYS}


# ---------- schemas the model sees ----------

TOOL_SCHEMAS = [
    {
        "name": "log_meal",
        "description": "Log something the user ate. Estimate calories and protein yourself from the description using typical UK portion sizes.",
        "input_schema": {
            "type": "object",
            "properties": {
                "description": {"type": "string", "description": "What was eaten, e.g. 'chicken wrap and protein shake'"},
                "calories": {"type": "integer", "description": "Estimated kcal"},
                "protein_g": {"type": "number", "description": "Estimated grams of protein"},
                "eaten_on": {"type": "string", "description": "'today', 'yesterday' or YYYY-MM-DD. Defaults to today."},
            },
            "required": ["description", "calories", "protein_g"],
        },
    },
    {
        "name": "delete_meal",
        "description": "Delete a logged meal by its id (get ids from get_daily_nutrition).",
        "input_schema": {
            "type": "object",
            "properties": {"meal_id": {"type": "integer"}},
            "required": ["meal_id"],
        },
    },
    {
        "name": "get_daily_nutrition",
        "description": "Get meals logged on a day, totals, targets and what's remaining.",
        "input_schema": {
            "type": "object",
            "properties": {"day": {"type": "string", "description": "'today', 'yesterday' or YYYY-MM-DD"}},
        },
    },
    {
        "name": "set_targets",
        "description": "Set the user's daily calorie and/or protein targets.",
        "input_schema": {
            "type": "object",
            "properties": {"calories": {"type": "integer"}, "protein_g": {"type": "number"}},
        },
    },
    {
        "name": "add_class",
        "description": "Add a weekly recurring class to the timetable.",
        "input_schema": {
            "type": "object",
            "properties": {
                "module": {"type": "string", "description": "e.g. 'CS260 Algorithms lecture'"},
                "day": {"type": "string", "description": "Weekday name, e.g. 'Monday'"},
                "start_time": {"type": "string", "description": "24h HH:MM"},
                "end_time": {"type": "string", "description": "24h HH:MM"},
                "location": {"type": "string"},
            },
            "required": ["module", "day", "start_time", "end_time"],
        },
    },
    {
        "name": "remove_class",
        "description": "Remove a class from the timetable by id.",
        "input_schema": {
            "type": "object",
            "properties": {"class_id": {"type": "integer"}},
            "required": ["class_id"],
        },
    },
    {
        "name": "get_schedule",
        "description": "Get classes for one day.",
        "input_schema": {
            "type": "object",
            "properties": {"day": {"type": "string", "description": "'today', 'tomorrow', weekday name or YYYY-MM-DD"}},
        },
    },
    {
        "name": "get_week_schedule",
        "description": "Get the full weekly timetable.",
        "input_schema": {"type": "object", "properties": {}},
    },
]

TOOL_FUNCTIONS = {
    "log_meal": log_meal,
    "delete_meal": delete_meal,
    "get_daily_nutrition": get_daily_nutrition,
    "set_targets": set_targets,
    "add_class": add_class,
    "remove_class": remove_class,
    "get_schedule": get_schedule,
    "get_week_schedule": get_week_schedule,
}


def run_tool(name: str, args: dict) -> tuple[str, bool]:
    """Run a tool by name. Returns (json_output, is_error)."""
    func = TOOL_FUNCTIONS.get(name)
    if func is None:
        return json.dumps({"error": f"Unknown tool: {name}"}), True
    try:
        return json.dumps(func(**args)), False
    except Exception as e:  # send the error back so the model can recover
        return json.dumps({"error": str(e)}), True
