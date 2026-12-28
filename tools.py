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

from db import get_conn, session_path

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


def get_nutrition_history(days: int = 7) -> dict:
    """Daily calorie/protein totals for the last `days` days (today included).

    Days with no meals are returned with logged=False. They're left out of the
    averages, because an unlogged day usually means "forgot", not "ate nothing"."""
    days = max(1, min(int(days), 365))
    today = date.today()
    start = today - timedelta(days=days - 1)
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT eaten_on, SUM(calories) AS calories, SUM(protein_g) AS protein_g "
            "FROM meals WHERE eaten_on BETWEEN ? AND ? GROUP BY eaten_on",
            (start.isoformat(), today.isoformat()),
        ).fetchall()
    by_day = {r["eaten_on"]: r for r in rows}

    history = []
    for i in range(days):
        d = start + timedelta(days=i)
        r = by_day.get(d.isoformat())
        history.append({
            "date": d.isoformat(),
            "weekday": DAYS[d.weekday()],
            "logged": r is not None,
            "calories": int(r["calories"]) if r else 0,
            "protein_g": round(r["protein_g"], 1) if r else 0.0,
            "in_progress": d == today,  # today's totals may still grow
        })

    targets = get_targets()
    logged = [h for h in history if h["logged"]]

    def avg(key):
        return round(sum(h[key] for h in logged) / len(logged), 1) if logged else None

    summary = {
        "days": days,
        "days_logged": len(logged),
        "avg_calories": avg("calories"),
        "avg_protein_g": avg("protein_g"),
        "days_protein_target_met": (
            sum(h["protein_g"] >= targets["protein_g"] for h in logged) if targets["protein_g"] else None
        ),
        "days_over_calorie_target": (
            sum(h["calories"] > targets["calories"] for h in logged) if targets["calories"] else None
        ),
    }
    return {"from": start.isoformat(), "to": today.isoformat(), "targets": targets, "summary": summary, "history": history}


# ---------- schedule ----------

def _clean_time(value: str, field: str) -> str:
    """Parse a 24h time and return it zero-padded ("9:00" -> "09:00"), so times sort and parse correctly later."""
    try:
        return datetime.strptime(value, "%H:%M").strftime("%H:%M")
    except (TypeError, ValueError):
        raise ValueError(f"{field} {value!r} isn't a valid 24-hour time like 09:00 or 14:30") from None


def _clean_times(start_time: str, end_time: str) -> tuple[str, str]:
    """Validate a start/end pair: both valid 24h times, end after start."""
    start_time = _clean_time(start_time, "start_time")
    end_time = _clean_time(end_time, "end_time")
    if end_time <= start_time:  # safe to compare as strings now they're zero-padded
        raise ValueError(f"end_time {end_time} must be after start_time {start_time}")
    return start_time, end_time


def add_class(module: str, day: str, start_time: str, end_time: str, location: str | None = None) -> dict:
    weekday = _resolve_weekday(day)
    start_time, end_time = _clean_times(start_time, end_time)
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


def add_event(title: str, date: str, start_time: str, end_time: str, location: str | None = None) -> dict:
    """Add a one-off personal event on a specific date."""
    on = _resolve_day(date)  # same date parsing as get_schedule ('tomorrow', 'Friday', YYYY-MM-DD)
    start_time, end_time = _clean_times(start_time, end_time)
    with get_conn() as conn:
        cur = conn.execute(
            "INSERT INTO personal_events (title, date, start_time, end_time, location) VALUES (?, ?, ?, ?, ?)",
            (title, on.isoformat(), start_time, end_time, location),
        )
    return {"added": True, "id": cur.lastrowid, "date": on.isoformat(), "day": DAYS[on.weekday()]}


def remove_event(event_id: int) -> dict:
    with get_conn() as conn:
        cur = conn.execute("DELETE FROM personal_events WHERE id = ?", (event_id,))
    return {"removed": cur.rowcount > 0, "id": event_id}


def get_schedule(day: str | None = None) -> dict:
    """Everything on one date, sorted by start time: synced timetable events,
    manual weekly classes and personal events.

    Each item's `source` says where it came from. Personal events have a
    `title` instead of a `module`, so they can't be mistaken for lectures."""
    on = _resolve_day(day)
    weekday = DAYS[on.weekday()]
    with get_conn() as conn:
        events = conn.execute(
            "SELECT start_at, end_at, module, type, location FROM events WHERE date(start_at) = ?",
            (on.isoformat(),),
        ).fetchall()
        manual = conn.execute(
            "SELECT id, start_time, end_time, module, location FROM classes WHERE day = ?",
            (weekday,),
        ).fetchall()
        personal = conn.execute(
            "SELECT id, start_time, end_time, title, location FROM personal_events WHERE date = ?",
            (on.isoformat(),),
        ).fetchall()
    # Timetable events have no id: they're managed by syncing, not remove_class.
    classes = [
        {"id": None, "start_time": e["start_at"][11:16], "end_time": e["end_at"][11:16],
         "module": e["module"], "type": e["type"], "location": e["location"], "source": "timetable"}
        for e in events
    ]
    classes += [{**dict(r), "type": None, "source": "manual"} for r in manual]
    classes += [{**dict(r), "source": "personal"} for r in personal]
    classes.sort(key=lambda c: c["start_time"])
    return {"day": weekday, "date": on.isoformat(), "classes": classes}


def get_week_schedule() -> dict:
    """Classes and personal events for the next 7 days, starting today."""
    today = date.today()
    week = {}
    for i in range(7):
        s = get_schedule((today + timedelta(days=i)).isoformat())
        week[f"{s['day']} {s['date']}"] = s["classes"]
    return week


# ---------- free time ----------

def _to_minutes(hhmm: str) -> int:
    """'09:30' -> 570. Raises ValueError if it isn't a valid 24h time."""
    parsed = datetime.strptime(hhmm, "%H:%M")
    return parsed.hour * 60 + parsed.minute


def _to_hhmm(minutes: int) -> str:
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


def _busy_entry(item: dict) -> dict:
    """A schedule item as shown in find_free_time's 'busy' list."""
    if item["source"] == "personal":
        return {"start": item["start_time"], "end": item["end_time"], "title": item["title"], "source": "personal"}
    return {"start": item["start_time"], "end": item["end_time"], "module": item["module"]}


def find_free_time(
    day: str | None = None,
    days: int = 1,
    day_start: str = "08:00",
    day_end: str = "22:00",
    min_minutes: int = 30,
    now: datetime | None = None,
) -> dict:
    """Gaps between classes and personal events, for `days` days from `day`,
    within day_start-day_end.

    Overlapping items are merged, gaps shorter than min_minutes are dropped,
    and for today only time from `now` on counts."""
    open_at, close_at = _to_minutes(day_start), _to_minutes(day_end)
    if open_at >= close_at:
        raise ValueError("day_start must be before day_end")
    now = now or datetime.now(UK)
    first = _resolve_day(day)

    results = []
    for i in range(max(1, min(int(days), 14))):
        d = first + timedelta(days=i)
        schedule = get_schedule(d.isoformat())
        cursor = open_at  # everything before the cursor is busy or in the past
        if d == now.date():
            now_rounded = -(-(now.hour * 60 + now.minute) // 5) * 5  # up to next 5 min
            cursor = max(cursor, now_rounded)

        # Sweep through classes and events in start order, recording the gap before each one.
        gaps = []
        for c in schedule["classes"]:  # already sorted by start_time
            gaps.append((cursor, min(_to_minutes(c["start_time"]), close_at)))
            cursor = max(cursor, _to_minutes(c["end_time"]))
        gaps.append((cursor, close_at))

        free = [
            {"start": _to_hhmm(a), "end": _to_hhmm(b), "minutes": b - a}
            for a, b in gaps
            if b - a >= max(1, int(min_minutes))
        ]
        results.append({
            "day": schedule["day"],
            "date": schedule["date"],
            "free": free,
            "busy": [_busy_entry(c) for c in schedule["classes"]],
        })
    return {"window": f"{day_start}-{day_end}", "min_minutes": min_minutes, "days": results}


# ---------- timetable sync (.ics) ----------

# Tabula titles end in the module code plus a letter for the session type,
# e.g. "CS258 Database Systems CS258L".
SESSION_TYPES = {"L": "lecture", "S": "seminar", "P": "lab"}


def _split_title(summary: str) -> tuple[str, str | None]:
    """'CS260 Algorithms CS260L {2-10}' -> ('CS260 Algorithms', 'lecture')."""
    words = re.sub(r"\{[^}]*\}", "", summary).split()  # drop week lists like {2-10}
    if not words:
        return "Untitled", None
    code, kind, kept = words[0], None, []
    for w in words:
        # A word like "CS260L" is the code plus a one-letter session type.
        if w != code and w.startswith(code) and len(w) == len(code) + 1:
            kind = SESSION_TYPES.get(w[-1])
        else:
            kept.append(w)
    return " ".join(kept), kind


def _to_uk(value: datetime) -> datetime:
    """Convert to UK local time; times without a zone are already local."""
    return (value if value.tzinfo else value.replace(tzinfo=UK)).astimezone(UK)


def parse_ics(ics: str | bytes) -> list[dict]:
    """Turn .ics text into dated events in UK local time.

    Skips cancelled and all-day events. Each VEVENT is one session (Tabula
    lists every occurrence separately rather than using repeat rules)."""
    events = []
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
        start, end = _to_uk(start), _to_uk(end)  # UTC "Z" times -> GMT/BST
        module, kind = _split_title(str(ev.get("SUMMARY", "")))
        events.append({
            "uid": str(ev.get("UID") or f"{start.isoformat()}-{module}"),
            "start_at": start.strftime("%Y-%m-%dT%H:%M"),
            "end_at": end.strftime("%Y-%m-%dT%H:%M"),
            "module": module,
            "type": kind,
            "location": str(ev["LOCATION"]) if ev.get("LOCATION") else None,
        })
    return events


def _download_ics() -> bytes:
    """Fetch the calendar from TIMETABLE_ICS_URL (set in .env)."""
    if session_path.get():  # never load the owner's real timetable for a visitor
        raise ValueError("Syncing is turned off in the demo, which uses a sample timetable.")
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


def sync_timetable(ics: str | bytes | None = None, now: datetime | None = None) -> dict:
    """Sync events from the .ics (downloaded if not given).

    Future events (starting from `now`) are deleted and re-inserted, so changes
    are picked up and re-running never duplicates. Past events are history:
    added if missing (e.g. on the first sync) but never changed."""
    now_str = (now or datetime.now(UK)).strftime("%Y-%m-%dT%H:%M")
    events = parse_ics(ics if ics is not None else _download_ics())
    if not events:
        # Probably a bad download: keep the old timetable rather than wiping it.
        raise ValueError("No classes found in the calendar; kept the existing timetable.")
    future = [e for e in events if e["start_at"] >= now_str]
    past = [e for e in events if e["start_at"] < now_str]
    columns = "(uid, start_at, end_at, module, type, location) VALUES (:uid, :start_at, :end_at, :module, :type, :location)"
    with get_conn() as conn:  # one transaction: all-or-nothing
        replaced = conn.execute("DELETE FROM events WHERE start_at >= ?", (now_str,)).rowcount
        conn.executemany(f"INSERT OR REPLACE INTO events {columns}", future)
        before = conn.total_changes
        conn.executemany(f"INSERT OR IGNORE INTO events {columns}", past)
        past_added = conn.total_changes - before
        conn.execute("INSERT OR REPLACE INTO settings VALUES ('timetable_synced_at', ?)", (now_str.replace("T", " "),))
    return {"upcoming": len(future), "replaced": replaced, "past_added": past_added}


def timetable_synced_at() -> str | None:
    with get_conn() as conn:
        row = conn.execute("SELECT value FROM settings WHERE key = 'timetable_synced_at'").fetchone()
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
        "name": "get_nutrition_history",
        "description": "Get daily calorie and protein totals for the last N days (today included), with averages and how many days hit the targets. Use for trend questions like 'how was my protein this week?'. Days with nothing logged are excluded from averages; today may be incomplete.",
        "input_schema": {
            "type": "object",
            "properties": {"days": {"type": "integer", "description": "How many days back, e.g. 7 for this week, 30 for this month. Default 7."}},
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
        "description": "Manually add a weekly recurring class (for things not in the synced university timetable). For one-off plans like appointments, use add_event.",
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
        "description": "Remove a manually added class by id. Synced timetable events (id null) can't be removed this way.",
        "input_schema": {
            "type": "object",
            "properties": {"class_id": {"type": "integer"}},
            "required": ["class_id"],
        },
    },
    {
        "name": "add_event",
        "description": "Add a one-off personal event on a specific date, e.g. 'dentist on 6 January at 2pm'. If the user gives no end time, assume a sensible length (e.g. 1 hour) and say so.",
        "input_schema": {
            "type": "object",
            "properties": {
                "title": {"type": "string", "description": "e.g. 'Dentist'"},
                "date": {"type": "string", "description": "YYYY-MM-DD (the next such date if no year is given), 'today', 'tomorrow' or a weekday name (= the next one, today included)"},
                "start_time": {"type": "string", "description": "24h HH:MM"},
                "end_time": {"type": "string", "description": "24h HH:MM"},
                "location": {"type": "string"},
            },
            "required": ["title", "date", "start_time", "end_time"],
        },
    },
    {
        "name": "remove_event",
        "description": "Remove a personal event by id (items with source 'personal' in get_schedule).",
        "input_schema": {
            "type": "object",
            "properties": {"event_id": {"type": "integer"}},
            "required": ["event_id"],
        },
    },
    {
        "name": "get_schedule",
        "description": "Get everything on one date: synced timetable events, manual weekly classes and personal events (source 'personal', with a title instead of a module).",
        "input_schema": {
            "type": "object",
            "properties": {"day": {"type": "string", "description": "'today', 'tomorrow', a weekday name (= the next one, today included) or YYYY-MM-DD"}},
        },
    },
    {
        "name": "find_free_time",
        "description": "Find free slots between classes and personal events. Use for 'when am I free?' and whenever suggesting a time for the gym, meals or study. Past time today is already excluded. Only knows about plans stored here.",
        "input_schema": {
            "type": "object",
            "properties": {
                "day": {"type": "string", "description": "First day: 'today', 'tomorrow', a weekday name (= the next one) or YYYY-MM-DD. Default today."},
                "days": {"type": "integer", "description": "How many consecutive days to search, 1-14. Default 1; use 7 for 'this week'."},
                "day_start": {"type": "string", "description": "Earliest time to consider, 24h HH:MM. Default 08:00."},
                "day_end": {"type": "string", "description": "Latest time to consider, 24h HH:MM. Default 22:00."},
                "min_minutes": {"type": "integer", "description": "Ignore gaps shorter than this, e.g. 90 for a gym session. Default 30."},
            },
        },
    },
    {
        "name": "get_week_schedule",
        "description": "Get classes and personal events for the next 7 days, starting today.",
        "input_schema": {"type": "object", "properties": {}},
    },
    {
        "name": "sync_timetable",
        "description": "Download the user's university timetable from their calendar link and replace all future events with it. Use when they ask to import, refresh or sync their timetable.",
        "input_schema": {"type": "object", "properties": {}},
    },
]

TOOL_FUNCTIONS = {
    "log_meal": log_meal,
    "delete_meal": delete_meal,
    "get_daily_nutrition": get_daily_nutrition,
    "get_nutrition_history": get_nutrition_history,
    "set_targets": set_targets,
    "add_class": add_class,
    "remove_class": remove_class,
    "add_event": add_event,
    "remove_event": remove_event,
    "get_schedule": get_schedule,
    "get_week_schedule": get_week_schedule,
    "find_free_time": find_free_time,
    "sync_timetable": sync_timetable,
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
