"""System prompt = core/rules.md (static, cacheable). The per-call part is the user message."""
from pathlib import Path

RULES = Path(__file__).resolve().parents[1] / "core" / "rules.md"


def system_prompt() -> str:
    return RULES.read_text()


def user_message(question: str, as_of: str) -> str:
    return (f"As-of date (today): {as_of}\n"
            f"Question: {question}\n\n"
            "Work through the analyst workflow with the tools, then finish: submit_analysis then write_answer, or submit_no_answer.")


if __name__ == "__main__":
    print(system_prompt())
