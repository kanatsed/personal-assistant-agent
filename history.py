"""Saves the conversation to SQLite so it survives refreshes and restarts.

Messages are stored as JSON in the same shape the API uses, including tool
calls and results, so the model can pick up exactly where it left off.
"""

import json

from db import get_conn


def save_messages(messages: list[dict]) -> None:
    """Append messages in one transaction, so a turn is saved whole or not at all."""
    with get_conn() as conn:
        conn.executemany(
            "INSERT INTO messages (role, content) VALUES (?, ?)",
            [(m["role"], json.dumps(m["content"])) for m in messages],
        )


def load_messages() -> list[dict]:
    with get_conn() as conn:
        rows = conn.execute("SELECT role, content FROM messages ORDER BY id").fetchall()
    return [{"role": r["role"], "content": json.loads(r["content"])} for r in rows]


def clear_messages() -> None:
    with get_conn() as conn:
        conn.execute("DELETE FROM messages")


def is_user_turn(message: dict) -> bool:
    """True for something the user typed (tool results also have role 'user')."""
    return message["role"] == "user" and message["content"][0]["type"] == "text"


def recent_turns(messages: list[dict], max_turns: int) -> list[dict]:
    """The last max_turns exchanges. Cuts only where the user spoke, so a tool
    call is never separated from its result (the API rejects that)."""
    starts = [i for i, m in enumerate(messages) if is_user_turn(m)]
    return messages[starts[-max_turns]:] if len(starts) > max_turns else messages


def without_thinking(messages: list[dict]) -> list[dict]:
    """Drop the model's thinking blocks from a finished turn.

    The API ties each one to the exact conversation before it, so they're
    rejected once older turns are trimmed. They're only needed mid-turn."""
    return [
        {**m, "content": [b for b in m["content"] if b["type"] not in ("thinking", "redacted_thinking")]}
        for m in messages
    ]


def to_chat(messages: list[dict]) -> list[tuple[str, str]]:
    """(role, text) pairs for the UI: what was typed and final replies, no tool traffic."""
    chat = []
    for m in messages:
        blocks = m["content"]
        if is_user_turn(m):
            chat.append(("user", blocks[-1]["text"]))  # block 0 is the timestamp
        elif m["role"] == "assistant" and not any(b["type"] == "tool_use" for b in blocks):
            chat.append(("assistant", "".join(b["text"] for b in blocks if b["type"] == "text")))
    return chat
