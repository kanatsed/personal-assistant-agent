# Personal Assistant Agent

An LLM-powered personal assistant that tracks nutrition and manages a university timetable through natural language. It's built on the Anthropic API with tool use, SQLite storage and a Streamlit web UI.

> "Had a chicken wrap and a protein shake" → estimates and logs calories and protein
> "Import my timetable" → downloads the university calendar (.ics) and stores every session
> "What have I got tomorrow?" → reads the timetable
> "I've got lectures till 4, how much protein do I still need today?" → combines both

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
- **Tools:** `log_meal`, `delete_meal`, `get_daily_nutrition`, `set_targets`, `add_class`, `remove_class`, `get_schedule`, `get_week_schedule`, `import_timetable`.
- **Timetable import:** reads a private `.ics` link (Warwick Tabula export) from `.env`, converts UTC times to UK time, skips cancelled/all-day events and cleans titles. Each import replaces the previous one in a single transaction, and a failed download keeps the old timetable. Error messages never include the link, since it contains a private token.
- **Error handling:** tool exceptions go back to the model as `is_error` results so it can recover, rather than crashing the app.

## Setup

```bash
python3.12 -m venv .venv   # Python 3.10+ && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env   # add your Anthropic API key and (optionally) TIMETABLE_ICS_URL
streamlit run app.py   # web UI
python main.py         # or terminal
pytest                 # tests
```

## Tech

Python · Anthropic API (tool use) · SQLite · Streamlit · pytest

## Roadmap

- Weekly nutrition charts
- Free-time finder and meal/gym planning
- Persistent chat history
