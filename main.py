"""Terminal version. Run with: python main.py"""

from dotenv import load_dotenv

load_dotenv()

from agent import Agent  # noqa: E402
from db import init_db  # noqa: E402


def main():
    init_db()
    agent = Agent()
    print("Personal assistant. Type 'quit' to exit, 'clear' to delete the saved chat.\n")
    while True:
        user_input = input("You: ").strip()
        if user_input.lower() in ("quit", "exit"):
            break
        if user_input.lower() == "clear":
            agent.reset()
            print("Chat cleared.\n")
            continue
        if user_input:
            print(f"Assistant: {agent.chat(user_input)}\n")


if __name__ == "__main__":
    main()
