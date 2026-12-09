"""The agent loop: LLM <-> tools until the model gives a final answer."""

import os
from datetime import date

import anthropic

from tools import TOOL_SCHEMAS, run_tool

MODEL = os.getenv("MODEL", "claude-haiku-5-5")
MAX_STEPS = 10  # safety cap on tool calls per user message


def system_prompt() -> str:
    today = date.today()
    return f"""You are a personal assistant for a university student. You track their calories and protein and manage their class timetable.

Today is {today.strftime('%A %d %B %Y')} ({today.isoformat()}).

Rules:
- When the user says they ate something, estimate calories and protein using typical UK portions, call log_meal, and tell them the estimate is approximate.
- Always use tools to read stored data instead of guessing.
- For trend questions ("how was my protein this week?"), use get_nutrition_history and mention days that weren't logged.
- The timetable is synced from the university calendar (dated events, so it changes week to week and holidays have no classes) plus any weekly classes the user added manually.
- When planning (meals, gym, study), check the schedule and nutrition first.
- Be concise and practical."""


class Agent:
    def __init__(self, client: anthropic.Anthropic | None = None):
        self.client = client or anthropic.Anthropic()
        self.messages: list[dict] = []

    def chat(self, user_text: str) -> str:
        self.messages.append({"role": "user", "content": user_text})

        for _ in range(MAX_STEPS):
            response = self.client.messages.create(
                model=MODEL,
                max_tokens=1024,
                system=system_prompt(),
                tools=TOOL_SCHEMAS,
                messages=self.messages,
            )
            # Keep the full assistant turn (text + tool_use blocks) in history.
            self.messages.append({"role": "assistant", "content": response.content})

            if response.stop_reason != "tool_use":
                return "".join(b.text for b in response.content if b.type == "text")

            # Run every tool the model asked for, send results back as one user turn.
            results = []
            for block in response.content:
                if block.type == "tool_use":
                    output, is_error = run_tool(block.name, block.input)
                    results.append({
                        "type": "tool_result",
                        "tool_use_id": block.id,
                        "content": output,
                        "is_error": is_error,
                    })
            self.messages.append({"role": "user", "content": results})

        return "Sorry, I hit the tool-call limit for that request."

    def reset(self):
        self.messages = []
