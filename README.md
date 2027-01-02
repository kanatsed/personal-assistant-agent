# Personal Assistant Agent

**[Try the live demo](https://sedar-assistant.streamlit.app)** (made-up data, no sign-up; if it's asleep, click the button to wake it)

An LLM-powered personal assistant that tracks nutrition and manages a university timetable through natural language. It's built on the Anthropic API with tool use, SQLite storage and a Streamlit web UI.

- "Had a chicken wrap and a protein shake" → estimates and logs calories and protein
- "Sync my timetable" → downloads the university calendar (.ics) and stores every dated event
- "What have I got tomorrow?" → reads the timetable
- "Dentist on 6 January at 2pm" → saves a one-off personal event
- "Find me 90 minutes for the gym tomorrow and suggest when to eat" → finds real gaps between classes and plans around them
- "How was my protein this week?" → daily totals, averages and days the target was met
- "I've got lectures till 4, how much protein do I still need today?" → combines both

![Planning a gym session around classes](docs/chat.png)

![Nutrition tab with daily calories and protein against targets](docs/nutrition.png)

*Screenshots use the demo's made-up data.*

## How it works

```
User ──▶ Streamlit UI / CLI
             │
             ▼
         Agent loop (agent.py)
             │  messages + tool schemas
             ▼
         Claude API ──▶ tool_use request
             │
             ▼
         Tools (tools.py) ──▶ SQLite (db.py)
             │  tool_result
             └──────────▶ back to the model, repeat until a final answer
```

- **Agent loop:** the model gets the conversation and a set of JSON-schema tools. When it responds with `tool_use`, the matching Python function runs and the result is sent back. This repeats until the model replies with text, with a cap on steps.
- **Tools:** `log_meal`, `delete_meal`, `get_daily_nutrition`, `get_nutrition_history`, `set_targets`, `add_class`, `remove_class`, `add_event`, `remove_event`, `get_schedule`, `get_week_schedule`, `find_free_time`, `sync_timetable`.
- **Timetable sync:** reads a private `.ics` link (Warwick Tabula export) from `.env` and stores real dated events (start/end, module, type, location), since the timetable changes week to week. Each sync replaces all future events in one transaction, so re-running never duplicates; past events are kept as history. Times are converted from UTC to UK time, cancelled/all-day events are skipped, and a failed download keeps the old timetable. Error messages never include the link, since it contains a private token.
- **Personal events:** one-off plans like appointments go in their own `personal_events` table, not the synced `events` table, so re-syncing the timetable never deletes them. Schedules and the sidebar show them alongside classes but marked as personal (📌, with a title instead of a module), and the free-time finder plans around them.
- **Free-time finder:** gaps between classes and personal events are calculated in Python, not by the model, because LLMs are unreliable at time arithmetic. It merges overlapping items, skips time already passed today and ignores gaps that are too short; the model then plans gym, meals or study inside those slots.
- **Saved chat:** each finished turn, including tool calls, is stored in SQLite, so the conversation survives refreshes and restarts. Everything is kept, but only the last 20 exchanges are sent to the model to limit cost. Messages are stamped with the time sent, so "today" in an old message isn't misread.
- **Nutrition tab:** Altair bar charts of daily calories and protein for the last 7 or 30 days, each with its target line (two charts rather than one with two y-axes). Days with nothing logged show as gaps and are left out of averages, so forgetting to log doesn't look like eating nothing. A table view is included.
- **Error handling:** tool exceptions go back to the model as `is_error` results so it can recover, rather than crashing the app.

## Setup

```bash
python3.12 -m venv .venv   # Python 3.10+
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env   # add your Anthropic API key and (optionally) TIMETABLE_ICS_URL
streamlit run app.py   # web UI
python main.py         # or terminal
pytest                 # tests
```

## Public demo

The app has no login, so any copy without a `.env` file runs as a demo (or set `DEMO_MODE=1`):

- Each visitor gets a separate temporary SQLite database filled with made-up meals, classes and a personal event; anything they add, including personal events, stays in their own copy.
- Messages are limited per visitor and per day, to cap API costs.
- The real timetable link is never loaded, and error details aren't shown.

To host it on Streamlit Community Cloud, deploy `app.py` with Python 3.12 and add one secret:

```toml
ANTHROPIC_API_KEY = "a separate key with a low spend limit"
```

## Tech

Python · Anthropic API (tool use) · SQLite · Streamlit · Altair · icalendar · pytest
