"""Tools the agent can call.

Each tool is a plain Python function plus a JSON schema in TOOL_SCHEMAS
describing it to the model. run_tool() dispatches by name.
"""

import json
import os
import re
import urllib.request
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import icalendar

from db import get_conn

DAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
UK = ZoneInfo("Europe/London")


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


def _resolve_day(value: str | None) -> date:
    """Turn 'today' / 'tomorrow' / weekday name / YYYY-MM-DD into a date.

    A weekday name means the next one, counting today (e.g. 'Thursday' on a
    Thursday is today)."""
    today = date.today()
    if not value or value.lower() == "today":
        return today
    if value.lower() == "tomorrow":
        return today + timedelta(days=1)
    for i, d in enumerate(DAYS):
        if d.lower() == value.lower():
            return today + timedelta(days=(i - today.weekday()) % 7)
    return date.fromisoformat(value)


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
    """Classes on one date: weekly manual classes + imported sessions on that date."""
    on = _resolve_day(day)
    weekday = DAYS[on.weekday()]
    with get_conn() as conn:
        manual = conn.execute(
            "SELECT id, start_time, end_time, module, location FROM classes WHERE day = ?",
            (weekday,),
        ).fetchall()
        imported = conn.execute(
            "SELECT start_time, end_time, module, location FROM timetable_events WHERE on_date = ?",
            (on.isoformat(),),
        ).fetchall()
    classes = [{**dict(r), "source": "manual"} for r in manual]
    # Imported sessions have no id: they're managed by re-importing, not remove_class.
    classes += [{"id": None, **dict(r), "source": "timetable"} for r in imported]
    classes.sort(key=lambda c: c["start_time"])
    return {"day": weekday, "date": on.isoformat(), "classes": classes}


def get_week_schedule() -> dict:
    """Classes for the next 7 days, starting today."""
    today = date.today()
    week = {}
    for i in range(7):
        s = get_schedule((today + timedelta(days=i)).isoformat())
        week[f"{s['day']} {s['date']}"] = s["classes"]
    return week


# ---------- timetable import (.ics) ----------

# Tabula titles end in the module code plus a letter for the session type,
# e.g. "CS258 Database Systems CS258L".
SESSION_TYPES = {"L": "lecture", "S": "seminar", "P": "lab"}


def _clean_title(summary: str) -> str:
    """'CS260 Algorithms CS260L {2-10}' -> 'CS260 Algorithms lecture'."""
    words = re.sub(r"\{[^}]*\}", "", summary).split()  # drop week lists like {2-10}
    if not words:
        return "Untitled"
    code = words[0]
    return " ".join(
        SESSION_TYPES[w[-1]] if w != code and w[:-1] == code and w[-1] in SESSION_TYPES else w
        for w in words
    )


def parse_ics(ics: str | bytes) -> list[dict]:
    """Turn .ics text into dated sessions in UK local time.

    Skips cancelled and all-day events. Each event is one session (Tabula
    lists every occurrence separately rather than using repeat rules)."""
    sessions = []
    for ev in icalendar.Calendar.from_ical(ics).walk("VEVENT"):
        if str(ev.get("STATUS", "")).upper() == "CANCELLED":
            continue
        start = ev.decoded("DTSTART")
        if not isinstance(start, datetime):  # all-day event, not a class
            continue
        if "DTEND" in ev:
            end = ev.decoded("DTEND")
        else:
            end = start + (ev.decoded("DURATION") if "DURATION" in ev else timedelta(hours=1))
        # Times without a zone are local; UTC times ("Z") get converted, so
        # BST is handled for us.
        start = (start if start.tzinfo else start.replace(tzinfo=UK)).astimezone(UK)
        end = (end if end.tzinfo else end.replace(tzinfo=UK)).astimezone(UK)
        sessions.append({
            "uid": str(ev.get("UID") or f"{start.isoformat()}-{ev.get('SUMMARY')}"),
            "on_date": start.date().isoformat(),
            "start_time": start.strftime("%H:%M"),
            "end_time": end.strftime("%H:%M"),
            "module": _clean_title(str(ev.get("SUMMARY", ""))),
            "location": str(ev["LOCATION"]) if ev.get("LOCATION") else None,
        })
    return sessions


def _download_ics() -> bytes:
    """Fetch the calendar from TIMETABLE_ICS_URL (set in .env)."""
    url = os.getenv("TIMETABLE_ICS_URL", "").strip().strip("\"'")
    if not url:
        raise ValueError("TIMETABLE_ICS_URL is not set in .env")
    if url.startswith("webcal://"):
        url = "https://" + url[len("webcal://"):]
    try:
        with urllib.request.urlopen(url, timeout=20) as resp:
            return resp.read()
    except Exception as e:
        # Never include the URL in the message: it contains a private token.
        raise RuntimeError(f"Couldn't download the timetable ({type(e).__name__})") from None


def import_timetable(ics: str | bytes | None = None) -> dict:
    """Replace imported sessions with the ones in the .ics (downloaded if not given)."""
    sessions = parse_ics(ics if ics is not None else _download_ics())
    if not sessions:
        # Probably a bad download: keep the old timetable rather than wiping it.
        raise ValueError("No classes found in the calendar; kept the existing timetable.")
    with get_conn() as conn:  # one transaction: all-or-nothing
        conn.execute("DELETE FROM timetable_events")
        conn.executemany(
            "INSERT OR REPLACE INTO timetable_events VALUES "
            "(:uid, :on_date, :start_time, :end_time, :module, :location)",
            sessions,
        )
        conn.execute(
            "INSERT OR REPLACE INTO settings VALUES ('timetable_imported_at', ?)",
            (datetime.now(UK).strftime("%Y-%m-%d %H:%M"),),
        )
    dates = sorted(s["on_date"] for s in sessions)
    return {"imported": len(sessions), "from": dates[0], "to": dates[-1]}


def timetable_imported_at() -> str | None:
    with get_conn() as conn:
        row = conn.execute("SELECT value FROM settings WHERE key = 'timetable_imported_at'").fetchone()
    return row["value"] if row else None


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
        "description": "Manually add a weekly recurring class (for things not in the imported university timetable).",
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
        "description": "Remove a manually added class by id. Imported timetable classes (id null) can't be removed this way.",
        "input_schema": {
            "type": "object",
            "properties": {"class_id": {"type": "integer"}},
            "required": ["class_id"],
        },
    },
    {
        "name": "get_schedule",
        "description": "Get classes on one date (imported timetable + manual weekly classes).",
        "input_schema": {
            "type": "object",
            "properties": {"day": {"type": "string", "description": "'today', 'tomorrow', a weekday name (= the next one, today included) or YYYY-MM-DD"}},
        },
    },
    {
        "name": "get_week_schedule",
        "description": "Get classes for the next 7 days, starting today.",
        "input_schema": {"type": "object", "properties": {}},
    },
    {
        "name": "import_timetable",
        "description": "Download the user's university timetable from their calendar link and replace previously imported classes. Use when they ask to import, refresh or sync their timetable.",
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
    "import_timetable": import_timetable,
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
