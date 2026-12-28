"""The agent loop: LLM <-> tools until the model gives a final answer."""

import os
from datetime import date, datetime

import anthropic

import history
from tools import TOOL_SCHEMAS, UK, run_tool

MODEL = os.getenv("MODEL", "claude-haiku-5-5")
MAX_STEPS = 10  # safety cap on tool calls per user message
MAX_TURNS = 20  # past exchanges sent to the model; older ones stay saved

# Added to the prompt when older turns are left out, so the model doesn't deny them.
HIDDEN_NOTE = """
- This conversation has earlier messages that the user can see but you can't. Trust references to them, including your own, and never claim something wasn't said. If you need a detail from them, ask."""


def system_prompt() -> str:
    today = date.today()
    return f"""You are a personal assistant for a university student. You track their calories and protein and manage their class timetable.

Today is {today.strftime('%A %d %B %Y')} ({today.isoformat()}).

Rules:
- When the user says they ate something, estimate calories and protein using typical UK portions, call log_meal, and tell them the estimate is approximate.
- Always use tools to read stored data instead of guessing.
- For trend questions ("how was my protein this week?"), use get_nutrition_history and mention days that weren't logged.
- The timetable is synced from the university calendar (dated events, so it changes week to week and holidays have no classes) plus any weekly classes the user added manually.
- One-off plans (appointments, meetups) are personal events: add them with add_event, never add_class. In schedules they have source 'personal'; describe them as the user's own plans, not classes.
- When planning gym, meals or study, get slots from find_free_time (never work out gaps yourself) and suggest specific times. Check nutrition too when food is involved.
- Every time you suggest, including meals and snacks around a workout, must fall inside a free slot and never overlap anything in 'busy'. Back-to-back classes leave no time to eat between them.
- Free slots only account for classes and saved personal events, so say so if the user may have other plans.
- Each user message starts with the time it was sent. Words like 'today' in older messages mean that day, and older tool results may be out of date, so call the tool again for current data.
- Be concise and practical."""


def _text(text: str) -> dict:
    return {"type": "text", "text": text}


class Agent:
    """Continues the saved conversation and saves each new turn."""

    def __init__(self, client: anthropic.Anthropic | None = None):
        self.client = client or anthropic.Anthropic()
        self.messages: list[dict] = history.load_messages()

    def chat(self, user_text: str) -> str:
        sent = datetime.now(UK).strftime("[Sent %A %d %B %Y, %H:%M]")
        start = len(self.messages)
        self.messages.append({"role": "user", "content": [_text(sent), _text(user_text)]})
        try:
            reply = self._run()
        except Exception:
            if len(self.messages) == start + 1:
                self.messages.pop()  # nothing happened yet, so safe to just retry
            else:
                # Tools already ran (e.g. a meal was logged). Keep that on record
                # so a retry doesn't do it twice.
                self.messages.append({"role": "assistant", "content": [_text("(An error stopped me before I could reply.)")]})
                self._finish_turn(start)
            raise
        self._finish_turn(start)
        return reply

    def _finish_turn(self, start: int) -> None:
        """Tidy and save everything added since index `start`."""
        self.messages[start:] = history.without_thinking(self.messages[start:])
        history.save_messages(self.messages[start:])

    def _run(self) -> str:
        """Call the model and run its tools until it gives a final answer."""
        # Fixed for the whole turn, even past midnight.
        system = system_prompt()
        if len(history.recent_turns(self.messages, MAX_TURNS)) < len(self.messages):
            system += HIDDEN_NOTE
        for _ in range(MAX_STEPS):
            response = self.client.messages.create(
                model=MODEL,
                max_tokens=4096,  # room for long plans; 1024 cut replies off mid-sentence
                system=system,
                tools=TOOL_SCHEMAS,
                messages=history.recent_turns(self.messages, MAX_TURNS),
            )
            # Plain dicts rather than SDK objects, so they can be saved as JSON.
            content = [b.model_dump(mode="json", exclude_none=True) for b in response.content]

            if response.stop_reason != "tool_use":
                reply = "".join(b["text"] for b in content if b["type"] == "text")
                if not reply or any(b["type"] == "tool_use" for b in content):
                    # Cut off before finishing. An unanswered tool call or empty
                    # message in history would make the API reject every later turn.
                    reply = reply or "Sorry, I couldn't finish that reply. Please try again."
                    content = [_text(reply)]
                self.messages.append({"role": "assistant", "content": content})
                return reply

            # Run every tool the model asked for, send results back as one user turn.
            results = []
            for block in content:
                if block["type"] == "tool_use":
                    output, is_error = run_tool(block["name"], block["input"])
                    results.append({
                        "type": "tool_result",
                        "tool_use_id": block["id"],
                        "content": output,
                        "is_error": is_error,
                    })
            # Added together so a tool call is never left without its result.
            self.messages += [{"role": "assistant", "content": content}, {"role": "user", "content": results}]

        reply = "Sorry, I hit the tool-call limit for that request."
        self.messages.append({"role": "assistant", "content": [_text(reply)]})
        return reply

    def reset(self):
        """Forget the conversation, including the saved copy."""
        self.messages = []
        history.clear_messages()
