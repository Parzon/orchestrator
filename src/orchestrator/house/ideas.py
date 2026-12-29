"""The agent "ideas": put an idea into the owner's idea box, or say which are open.

One Markdown file an idea, as /opt/killer-projects/ideas/README.md describes. The cockpit and Claude Code read them.
"""

import hashlib
import re
import sys
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from orchestrator.files import write_atomically
from orchestrator.house.places import projects_folder
from orchestrator.house.speaking import CannotAnswerError, Event, Order, ask_back, counted, reply, serve
from orchestrator.phrases import normal

MOST_CHARACTERS = 4000
SPOKEN_IDEAS = 3
_COMMAND = re.compile(
    r"^\W*(?:(?:please|hey|ok(?:ay)?|so|um|uh)\W+)*"
    r"(?:(?:save|note(?: down)?|write down|add|put|store|record)\b[^:.,]{0,40}?\bideas?(?: box)?\b"
    r"|(?:i (?:have|got|had)|here is|heres|this is)\b[^:.,]{0,20}?\bidea\b|(?:new |my )?idea\b"
    r"|(?:save|add|put) (?:this|that|it)\b(?: (?:to|in|into) the idea box)?)"
    r"(?:\s*(?:that|to|about|for|of|like))?[\s:,.\-]*",
    re.IGNORECASE,
)
_ASKS = re.compile(r"^(?:which|what|whats|how many|how much|list|read|show|tell me|are there|any)\b")


@dataclass(frozen=True)
class Idea:
    """One idea file. `turn` is the request that made it, when the voice did."""

    created: str
    status: str
    turn: str
    text: str


def answer(order: Order) -> Iterator[Event]:
    """Save what was said as an idea, or tell the open ones."""
    folder = projects_folder() / "ideas"
    if _ASKS.match(normal(order.request)) and not order.answering:
        yield reply(*open_ideas(read_ideas(folder), order.request))
        return
    text = idea_text(order.request) or idea_text(order.said)
    if not text:
        yield ask_back("What is the idea?")
        return
    yield {"activity": "Writing it down"}
    save(folder, text, order.turn, datetime.now(UTC))
    yield reply(f"Saved in the idea box: {_short(text)}.", text)


def idea_text(request: str) -> str:
    """The idea without the words that ask to save it, beginning with a capital."""
    text = _COMMAND.sub("", " ".join(request.split()), count=1).strip()
    return text[:1].upper() + text[1:MOST_CHARACTERS]


def _short(text: str) -> str:
    words = re.split(r"(?<=[.!?])\s", text)[0].rstrip(".!? ").split()
    return " ".join(words[:14]) + (" and so on" if len(words) > 14 else "")


def read_ideas(folder: Path) -> list[Idea]:
    """All ideas, newest first. Files that are not ideas are left out."""
    try:
        files = [path for path in folder.iterdir() if path.suffix == ".md"]
        ideas = [_parse(path.read_text(encoding="utf-8", errors="replace")) for path in files]
    except OSError as error:
        raise CannotAnswerError("I cannot read the idea box.") from error
    return sorted((idea for idea in ideas if idea), key=lambda idea: idea.created, reverse=True)


def _parse(content: str) -> Idea | None:
    found = re.match(r"---\n(.*?)\n---\n+(.*)", content, re.DOTALL)
    if not found:
        return None
    header = dict(re.findall(r"^(\w+):\s*(.*?)\s*$", found.group(1), re.MULTILINE))
    if "created" not in header:
        return None
    return Idea(
        header["created"],
        header.get("status", "open").lower(),
        header.get("turn", ""),
        found.group(2).strip(),
    )


def open_ideas(ideas: list[Idea], request: str) -> tuple[str, str]:
    """The open ideas; when the last one was asked for, only that."""
    if re.search(r"\b(last|latest|newest)\b", request, re.IGNORECASE) and ideas:
        return f"Your last idea was: {_short(ideas[0].text)}.", ideas[0].text
    still = [idea for idea in ideas if idea.status == "open"]
    if not still:
        return "No idea is open.", ""
    named = "; ".join(_short(idea.text) for idea in still[:SPOKEN_IDEAS])
    first = "It is" if len(still) == 1 else "The newest" if len(still) > SPOKEN_IDEAS else "They are"
    show = "\n".join(f"- {idea.created[:10]}: {idea.text.splitlines()[0]}" for idea in still)
    return f"{counted(len(still), 'idea')} {'is' if len(still) == 1 else 'are'} open. {first}: {named}.", show


def save(folder: Path, text: str, turn: str, now: datetime) -> Path:
    """Write the idea and return its file. The same request, or the same text on the same day, makes one idea."""
    for idea in read_ideas(folder):
        if (turn and idea.turn == turn) or (idea.text == text and idea.created[:10] == f"{now:%Y-%m-%d}"):
            return folder
    slug = "-".join(re.findall(r"[a-z0-9]+", normal(text))[:5]) or "idea"
    name = f"{now.astimezone():%Y-%m-%d}-{slug}"
    path = folder / f"{name}.md"
    number = 2
    while path.exists():
        path = folder / f"{name}-{number}.md"
        number += 1
    idea_id = f"{now:%Y%m%d-%H%M%S}-{hashlib.sha256(text.encode()).hexdigest()[:8]}"
    header = f"---\nid: {idea_id}\nstatus: open\ncreated: {now:%Y-%m-%dT%H:%M:%SZ}\nturn: {turn or 'none'}\n---\n\n"
    try:
        write_atomically(path, (header + text + "\n").encode("utf-8", errors="replace"))
    except OSError as error:
        raise CannotAnswerError("I could not write into the idea box.") from error
    return path


if __name__ == "__main__":
    sys.exit(serve(answer))
