"""Tests for saved chat history, using a fake API client (no network)."""

from types import SimpleNamespace

import pytest
from anthropic.types import TextBlock, ThinkingBlock, ToolUseBlock

import db
import history
import tools
from agent import HIDDEN_NOTE, MAX_TURNS, Agent


@pytest.fixture(autouse=True)
def temp_db(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "test.db")
    db.init_db()


class FakeClient:
    """Plays back scripted responses and records what was sent."""

    def __init__(self, *responses):
        self.responses, self.sent, self.systems = list(responses), [], []
        self.messages = SimpleNamespace(create=self._create)

    def _create(self, **kwargs):
        self.sent.append(list(kwargs["messages"]))
        self.systems.append(kwargs["system"])
        response = self.responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return response


def says(text):
    return SimpleNamespace(stop_reason="end_turn", content=[TextBlock(type="text", text=text)])


def calls(name, args, stop_reason="tool_use"):
    return SimpleNamespace(stop_reason=stop_reason, content=[ToolUseBlock(type="tool_use", id="t1", name=name, input=args)])


MEAL = {"description": "eggs", "calories": 200, "protein_g": 14}


def test_new_agent_continues_the_conversation():
    Agent(FakeClient(calls("log_meal", MEAL), says("Logged!"))).chat("I had eggs")

    client = FakeClient(says("Eggs."))
    restarted = Agent(client)
    assert history.to_chat(restarted.messages) == [("user", "I had eggs"), ("assistant", "Logged!")]
    restarted.chat("What did I eat?")
    # The model sees the earlier turn, tool call and result included.
    types = [b["type"] for m in client.sent[0] for b in m["content"]]
    assert types == ["text", "text", "tool_use", "tool_result", "text", "text", "text"]


def test_messages_are_stamped_with_the_time_sent():
    Agent(FakeClient(says("Hi"))).chat("Hello")
    assert history.load_messages()[0]["content"][0]["text"].startswith("[Sent ")


def test_reset_deletes_chat_but_keeps_meals():
    agent = Agent(FakeClient(calls("log_meal", MEAL), says("Logged!")))
    agent.chat("I had eggs")
    agent.reset()
    assert Agent(FakeClient()).messages == []
    assert tools.get_daily_nutrition()["totals"]["calories"] == 200


def test_failure_before_anything_happened_is_not_saved():
    agent = Agent(FakeClient(RuntimeError("offline")))
    with pytest.raises(RuntimeError):
        agent.chat("I had eggs")
    assert agent.messages == history.load_messages() == []


def test_failure_after_a_tool_ran_is_saved():
    agent = Agent(FakeClient(calls("log_meal", MEAL), RuntimeError("offline")))
    with pytest.raises(RuntimeError):
        agent.chat("I had eggs")
    saved = history.load_messages()
    assert [m["role"] for m in saved] == ["user", "assistant", "user", "assistant"]
    assert saved == agent.messages


def test_cut_off_tool_call_is_not_saved():
    reply = Agent(FakeClient(calls("log_meal", {}, stop_reason="max_tokens"))).chat("I had eggs")
    assert "couldn't finish" in reply
    assert all(b["type"] == "text" for m in history.load_messages() for b in m["content"])


def test_only_recent_turns_are_sent_but_all_are_saved():
    for i in range(MAX_TURNS + 3):
        client = FakeClient(calls("get_week_schedule", {}), says("ok"))
        Agent(client).chat(f"message {i}")
        # The model is told about hidden messages only once there are some.
        assert (HIDDEN_NOTE in client.systems[0]) == (i >= MAX_TURNS)
    sent = client.sent[0]
    assert sum(history.is_user_turn(m) for m in sent) == MAX_TURNS
    assert history.is_user_turn(sent[0])  # never starts on an orphaned tool result
    assert len(history.to_chat(history.load_messages())) == 2 * (MAX_TURNS + 3)


def test_thinking_is_kept_mid_turn_but_not_saved():
    first = calls("get_week_schedule", {})
    first.content.insert(0, ThinkingBlock(type="thinking", thinking="hmm", signature="sig"))
    client = FakeClient(first, says("Nothing on."))
    agent = Agent(client)
    agent.chat("What's my week like?")
    assert client.sent[1][1]["content"][0]["type"] == "thinking"  # needed for the follow-up call
    assert agent.messages == history.load_messages()
    assert "thinking" not in {b["type"] for m in agent.messages for b in m["content"]}
