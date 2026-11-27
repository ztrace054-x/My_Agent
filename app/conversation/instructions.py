"""Build provider messages from reviewed local resources and conversation history."""
import logging
from pathlib import Path

CONFIG = Path(__file__).resolve().parents[2] / "config"
SKILLS = {"evidence-report": ("security report", "security finding report", "evidence report")}


def wire_messages(history):
    core = (CONFIG / "sora-core.md").read_text(encoding="utf-8").strip()
    messages = [{"role": "system", "content": core}]
    query = history[-1]["text"].casefold() if history else ""
    for name, triggers in SKILLS.items():
        if any(trigger in query for trigger in triggers):
            reference = (CONFIG / "skills" / name / "SKILL.md").read_text(encoding="utf-8")
            logging.getLogger(__name__).info("Loaded local reference %s v1", name)
            messages.append({"role": "user", "content": "Optional local reference material:\n" + reference})
            break
    messages.extend({"role": row["role"], "content": row["text"]} for row in history)
    return messages
