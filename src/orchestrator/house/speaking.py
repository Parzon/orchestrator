"""What all house agents share: read the order, print the events, end properly."""

import json
import sys
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any

ANSWER_SECONDS = 60

type Event = dict[str, Any]


class CannotAnswerError(Exception):
    """The agent cannot do it. str() is one sentence: "I cannot read the list."."""


@dataclass(frozen=True)
class Order:
    """What the voice wants. See docs/agents.md."""

    request: str
    said: str = ""
    context: str = ""
    confirmed: str | None = None
    turn: str = ""
    answering: bool = False


def read_order(line: str) -> Order:
    """Raises CannotAnswerError when it is not an order."""
    try:
        data = json.loads(line)
        request = str(data["request"]).strip()
    except (ValueError, KeyError, TypeError) as error:
        raise CannotAnswerError("I got an order that I cannot read.") from error
    confirmed = data.get("confirmed")
    return Order(
        request=request,
        said=str(data.get("said") or request),
        context=str(data.get("context") or ""),
        confirmed=confirmed if isinstance(confirmed, str) else None,
        turn=str(data.get("turn") or ""),
        answering=data.get("answering") is True,
    )


def serve(answer: Callable[[Order], Iterator[Event]]) -> int:
    """Answer the order on standard input. Returns the exit code."""
    try:
        for event in answer(read_order(sys.stdin.read())):
            sys.stdout.write(json.dumps(event) + "\n")
            sys.stdout.flush()
    except CannotAnswerError as error:
        sys.stderr.write(f"{error}\n")
        return 1
    return 0


def reply(text: str, show: str = "") -> Event:
    """The last event: what is spoken, and what the screen shows in addition."""
    return {"reply": text, "show": show} if show else {"reply": text}


def ask_back(text: str, show: str = "") -> Event:
    """A reply that expects an answer: the owner's next words come back to this agent, with `answering` set."""
    return {**reply(text, show), "expects": {"for_seconds": ANSWER_SECONDS}}


def listed(names: Sequence[str]) -> str:
    """Names as they are spoken: "a, b and c"."""
    return names[0] if len(names) == 1 else f"{', '.join(names[:-1])} and {names[-1]}" if names else ""


def counted(number: int, thing: str) -> str:
    """A number with its thing: "1 task", "3 tasks", "no tasks"."""
    return f"{number or 'no'} {thing}{'' if number == 1 else 's'}"


def ago(moment: datetime, now: datetime) -> str:
    """How long ago, roughly: "12 minutes", "3 hours", "2 days"."""
    minutes = max(int((now - moment).total_seconds() // 60), 0)
    if minutes < 60:
        return counted(minutes, "minute") if minutes else "a moment"
    if minutes < 48 * 60:
        return counted(round(minutes / 60), "hour")
    return counted(round(minutes / 1440), "day")
