"""Public demo mode: a throwaway database per visitor, made-up data, usage limits.

The app has no login, so a hosted copy must never show real data. Demo mode is
therefore the default anywhere without a .env file, which is never committed.
"""

import os
import random
import tempfile
import threading
import time
from datetime import date, timedelta
from pathlib import Path

import db
import tools

SESSION_LIMIT = 15      # messages per visitor
DAILY_LIMIT = 150       # messages per day across all visitors
MAX_CHARS = 500         # per message
KEEP_SECONDS = 24 * 3600
DEMO_DIR = Path(tempfile.gettempdir()) / "assistant-demo"

EXAMPLES = [
    "When am I free tomorrow?",
    "How was my protein this week?",
    "I had a chicken wrap for lunch",
]


def is_demo() -> bool:
    """DEMO_MODE=1/0 decides; otherwise it's a demo unless there's a local .env."""
    flag = os.getenv("DEMO_MODE", "").strip().lower()
    if flag:
        return flag not in ("0", "false", "no")
    return not (Path(__file__).parent / ".env").exists()


# ---------- one database per visitor ----------

def open_session(session_id: str) -> None:
    """Point this run at the visitor's own database, creating it if needed."""
    DEMO_DIR.mkdir(mode=0o700, exist_ok=True)
    path = DEMO_DIR / f"{session_id}.db"
    is_new = not path.exists()
    db.session_path.set(path)
    db.init_db()
    if is_new:
        _delete_old_sessions()
        _add_sample_data()


def _delete_old_sessions() -> None:
    for f in DEMO_DIR.glob("*.db"):
        try:
            if time.time() - f.stat().st_mtime > KEEP_SECONDS:
                f.unlink()
        except FileNotFoundError:
            pass  # another visitor's session got there first


# (description, kcal, protein)
BREAKFASTS = [("Porridge with banana", 380, 13), ("Eggs on toast", 360, 20), ("Greek yoghurt and granola", 410, 24)]
LUNCHES = [("Chicken wrap", 520, 34), ("Tuna pasta", 610, 38), ("Falafel salad box", 540, 19)]
DINNERS = [("Chicken stir fry with rice", 720, 48), ("Beef chilli", 780, 46), ("Veggie curry", 690, 22)]
SNACKS = [("Protein shake", 180, 27), ("Flapjack", 290, 5), ("Apple and peanut butter", 240, 7)]

# (weekday, start, end, module, type, location): invented, not a real timetable
CLASSES = [
    (0, "10:00", "11:00", "CS101 Programming", "lecture", "Hall A"),
    (0, "14:00", "16:00", "CS101 Programming", "lab", "Lab 2"),
    (1, "09:00", "10:00", "MA110 Discrete Maths", "lecture", "Hall B"),
    (1, "13:00", "14:00", "CS120 Computer Systems", "lecture", "Hall A"),
    (2, "11:00", "12:00", "MA110 Discrete Maths", "seminar", "Room 14"),
    (3, "10:00", "12:00", "CS120 Computer Systems", "lab", "Lab 1"),
    (3, "15:00", "16:00", "CS130 Web Development", "lecture", "Hall C"),
    (4, "09:00", "10:00", "CS130 Web Development", "seminar", "Room 8"),
    (4, "12:00", "13:00", "CS101 Programming", "lecture", "Hall A"),
]

# (days from today, title, start, end, location): a one-off personal event, so
# visitors see how it's shown next to classes. After 16:00, so it never clashes.
PERSONAL_EVENTS = [
    (1, "Dentist", "17:00", "17:45", "Campus Dental Practice"),
]


def _add_sample_data() -> None:
    today = date.today()
    rng = random.Random(7)  # same data for everyone
    tools.set_targets(calories=2200, protein_g=120)
    for ago in range(29, -1, -1):
        if ago in (5, 12, 13, 21):  # a few forgotten days, like real life
            continue
        day = (today - timedelta(days=ago)).isoformat()
        meals = [BREAKFASTS] if ago == 0 else [BREAKFASTS, LUNCHES, DINNERS, SNACKS, SNACKS]
        for options in meals:
            tools.log_meal(*rng.choice(options), eaten_on=day)

    monday = today - timedelta(days=today.weekday())
    with db.get_conn() as conn:
        for week in range(-1, 5):
            for n, (weekday, start, end, module, kind, location) in enumerate(CLASSES):
                day = (monday + timedelta(weeks=week, days=weekday)).isoformat()
                conn.execute(
                    "INSERT INTO events (uid, start_at, end_at, module, type, location) VALUES (?, ?, ?, ?, ?, ?)",
                    (f"demo-{week}-{n}", f"{day}T{start}", f"{day}T{end}", module, kind, location),
                )

    for ahead, title, start, end, location in PERSONAL_EVENTS:
        tools.add_event(title, (today + timedelta(days=ahead)).isoformat(), start, end, location)


# ---------- usage limits ----------

_lock = threading.Lock()
_usage = {"day": None, "count": 0}  # shared by all visitors; resets if the app restarts


def claim_message(used: int) -> str | None:
    """Count one message. Returns a reason if it isn't allowed, else None."""
    if used >= SESSION_LIMIT:
        return f"That's the demo limit of {SESSION_LIMIT} messages. Thanks for trying it!"
    with _lock:
        today = date.today()
        if _usage["day"] != today:
            _usage.update(day=today, count=0)
        if _usage["count"] >= DAILY_LIMIT:
            return "The demo has reached its message limit for today. Please come back tomorrow."
        _usage["count"] += 1
    return None
