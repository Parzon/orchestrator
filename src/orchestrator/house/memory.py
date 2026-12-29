"""The agent "memory": short facts the owner asks to remember, in a Markdown file they can read and edit.

One line a fact: "- 2026-12-29: The gate code is with Anand." The voice shows the whole file to the language model with
every question that needs it, so it stays short.
"""

import fcntl
import re
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

from orchestrator.files import write_atomically
from orchestrator.house.places import facts_file
from orchestrator.house.speaking import CannotAnswerError, Event, Order, ask_back, counted, reply, serve
from orchestrator.phrases import normal

MOST_FACTS = 60
MOST_CHARACTERS = 300
SPOKEN_FACTS = 4
WHICH = "Which one do you mean?"
HEADER = "# What the voice remembers\n\nOne line a fact. Edit or delete lines as you like.\n\n"

_REMEMBER = re.compile(
    r"^\W*(?:please\s+)?(?:remember|keep in mind|note|save|don'?t forget|do not forget)\b(?:\s+(?:that|this|the fact))?[\s:,]*",
    re.IGNORECASE,
)
_FORGET = re.compile(r"\b(?:forget|delete|remove|erase)\b")
_ASKS = re.compile(r"^(?:what|which|whats|who|when|where|do you|list|tell me|how)\b")
_SMALL = frozenset(
    [
        "a",
        "an",
        "the",
        "my",
        "me",
        "i",
        "you",
        "told",
        "said",
        "about",
        "that",
        "what",
        "of",
        "to",
        "is",
        "was",
        "it",
        "did",
        "fact",
        "memory",
        "in",
        "on",
        "for",
        "and",
    ]
)  # noqa: SIM905


def answer(order: Order) -> Iterator[Event]:
    """Remember, list, or ask before forgetting."""
    path = facts_file()
    if order.confirmed is not None:
        with alone(path):
            forget(path, order.confirmed)
        yield reply("Forgotten.")
        return
    facts = read_facts(path)
    words = normal(order.request)
    if order.answering and order.context.rstrip().endswith(WHICH):
        yield from ask_to_forget(facts, words)
        return
    if (
        not order.answering
        and _FORGET.search(words)
        and "dont forget" not in words
        and "do not forget" not in words
    ):
        yield from ask_to_forget(facts, words)
        return
    if _ASKS.match(words) and not order.answering:
        yield reply(*told(facts, words))
        return
    fact = " ".join(_REMEMBER.sub("", order.request, count=1).split()).rstrip(".")[:MOST_CHARACTERS]
    if not fact:
        yield ask_back("What should I remember?")
        return
    with alone(path):
        yield reply(remember(path, fact))


@contextmanager
def alone(path: Path) -> Iterator[None]:
    """Hold the facts while they are read and written, so that two requests at once lose nothing."""
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.with_suffix(".lock").open("w") as handle:
            fcntl.flock(handle, fcntl.LOCK_EX)
            yield
    except OSError as error:
        raise CannotAnswerError("I could not write it down.") from error


def remember(path: Path, fact: str) -> str:
    """Add one fact, once."""
    facts = read_facts(path)
    if any(normal(_text(line)) == normal(fact) for line in facts):
        return "I know that already."
    if len(facts) >= MOST_FACTS:
        raise CannotAnswerError(f"I remember {MOST_FACTS} things already. Tell me to forget one first.")
    fact = fact[:1].upper() + fact[1:]
    write_facts(path, [*facts, f"- {datetime.now(UTC).astimezone():%Y-%m-%d}: {fact}."])
    return f"I will remember: {fact}."


def read_facts(path: Path) -> list[str]:
    """The lines that are facts. No file means no facts."""
    try:
        content = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return []
    except (OSError, UnicodeDecodeError) as error:
        raise CannotAnswerError("I cannot read what I remember.") from error
    return [line.rstrip() for line in content.splitlines() if line.startswith("- ")]


def write_facts(path: Path, facts: list[str]) -> None:
    """Replace the facts. Everything else the owner wrote above them stays."""
    try:
        above = path.read_text(encoding="utf-8").split("\n- ", 1)[0] if path.exists() else ""
        above = HEADER if not above or above.startswith("- ") else above.rstrip("\n") + "\n\n"
        write_atomically(path, (above + "\n".join(facts) + "\n").encode("utf-8", errors="replace"))
    except (OSError, UnicodeDecodeError) as error:
        raise CannotAnswerError("I could not write it down.") from error


def _text(line: str) -> str:
    return re.sub(r"^- (?:\d{4}-\d\d-\d\d: )?", "", line).rstrip(".")


def _fitting(facts: list[str], words: str) -> list[str]:
    """The facts that share a word that matters with `words`, the best first."""
    wanted = set(words.split()) - _SMALL - {"forget", "remember", "delete", "remove", "know", "erase"}
    scored = [(len(wanted & set(normal(_text(line)).split())), line) for line in facts]
    most = max((score for score, _ in scored), default=0)
    return [line for score, line in scored if score == most and score]


def told(facts: list[str], words: str) -> tuple[str, str]:
    """The facts that were asked about, or all of them."""
    if not facts:
        return "You have not asked me to remember anything yet.", ""
    chosen = _fitting(facts, words) or facts[::-1]
    named = " ".join(f"{_text(line)}." for line in chosen[:SPOKEN_FACTS])
    more = f"I remember {counted(len(facts), 'thing')}: " if len(chosen) == len(facts) else ""
    return more + named, "\n".join(chosen)


def ask_to_forget(facts: list[str], words: str) -> Iterator[Event]:
    """Deleting needs a tap. The action is the fact itself, so that an edited file cannot make it hit another one."""
    chosen = _fitting(facts, words)
    if len(chosen) != 1:
        yield (
            ask_back(WHICH, "\n".join(chosen)) if chosen else reply("I do not remember anything about that.")
        )
        return
    yield {"confirm": {"id": chosen[0], "text": f"Forget this: {_text(chosen[0])}?", "tap": True}}


def forget(path: Path, line: str) -> None:
    """Delete one fact. When it is gone already, that is fine too."""
    facts = read_facts(path)
    if line in facts:
        write_facts(path, [fact for fact in facts if fact != line])


if __name__ == "__main__":
    sys.exit(serve(answer))
