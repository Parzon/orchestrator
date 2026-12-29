"""The agent "night-shift": how far the coding queues are; stop or resume one after the owner's tap."""

import difflib
import re
import sys
from collections.abc import Iterator
from typing import Any

from orchestrator.house.places import run_program, server_state
from orchestrator.house.speaking import (
    CannotAnswerError,
    Event,
    Order,
    ask_back,
    counted,
    listed,
    reply,
    serve,
)
from orchestrator.phrases import normal

_STOP = re.compile(r"\b(stop|pause|halt|hold|end|cancel|band)\b")
_RESUME = re.compile(r"\b(resume|restart|unpause|start|continue|go on|chalu)\b")
_ALL = re.compile(r"\b(all|every|queues|everything)\b")
_NOT_A_NAME = re.compile(
    r"\b(stop|pause|halt|hold|end|cancel|band|resume|restart|unpause|start|continue|go|on|again|the|queues?|named|called|"
    r"please|now|of|night|shift|coding|that|my|please)\b"
)


_QUESTION = re.compile(
    r"\b(how|many|much|tasks?|are|is|left|in|doing|far|status|what|s|hows|whats|it|today|so)\b"
)


def answer(order: Order) -> Iterator[Event]:
    """Progress, or a question before a queue is stopped or resumed."""
    if order.confirmed is not None:
        yield from act(order.confirmed)
        return
    yield {"activity": "Looking at the queues"}
    state = server_state().get("queues") or {}
    if not state.get("ok"):
        raise CannotAnswerError("I cannot read the queues at the moment.")
    queues = state["value"]
    words = normal(order.request)
    if order.answering and (
        asked := re.search(r"Which one\? (Active|Stopped) are [^\n]*$", order.context.rstrip())
    ):
        words += " stop" if asked.group(1) == "Active" else " resume"
    verb = "stop" if _STOP.search(words) else "resume" if _RESUME.search(words) else None
    yield from (
        question(verb, words, queues) if verb else iter([reply(progress(words, queues), shown(queues))])
    )


def question(verb: str, words: str, queues: list[dict[str, Any]]) -> Iterator[Event]:
    """Ask before anything is changed. The action names the queue and what is to happen to it."""
    fitting = [queue for queue in queues if queue["stopped"] == (verb == "resume")]
    state = "stopped" if verb == "resume" else "active"
    if not fitting:
        yield reply(f"No queue is {state}.")
        return
    queue = find_queue(words, fitting)
    other = find_queue(words, queues) if queue is None else None
    if other is not None:
        yield reply(f"{other['name']} is {'not stopped' if verb == 'resume' else 'stopped already'}.")
        return
    if queue is None:
        yield ask_back(f"Which one? {state.capitalize()} are {listed([queue['name'] for queue in fitting])}.")
        return
    left = f"{queue['done']} of {queue['total']} tasks are done"
    yield {
        "confirm": {
            "id": f"{verb}:{queue['name']}",
            "text": f"{verb.capitalize()} the queue {queue['name']}? {left}.",
            "tap": True,
        }
    }


def act(action: str) -> Iterator[Event]:
    """Do what the owner has tapped yes to. Doing it twice is the same as once."""
    found = re.fullmatch(r"(stop|resume):([A-Za-z0-9][A-Za-z0-9_-]*)", action)
    if not found:
        raise CannotAnswerError("I do not know this action, so I did nothing.")
    verb, name = found.groups()
    yield {"activity": f"{'Stopping' if verb == 'stop' else 'Resuming'} {name}"}
    run_program(["nightshift", verb, name])
    if verb == "stop":
        yield reply(f"{name} is stopped. A task that is running now is finished first.")
    else:
        yield reply(f"{name} goes on with the next round, within ten minutes.")


def find_queue(words: str, queues: list[dict[str, Any]]) -> dict[str, Any] | None:
    """The queue that is named, also when speech recognition wrote it apart: "in box one" is inbox1."""
    if _ALL.search(words) and len(queues) != 1:
        return None
    joined = _joined(_NOT_A_NAME.sub(" ", words))
    if not joined:
        return queues[0] if len(queues) == 1 else None
    likeness = [
        (difflib.SequenceMatcher(None, _joined(queue["name"]), joined).ratio(), queue) for queue in queues
    ]
    likeness.sort(key=lambda pair: pair[0], reverse=True)
    if not likeness or likeness[0][0] < 0.7 or (len(likeness) > 1 and likeness[1][0] > likeness[0][0] - 0.05):
        return None
    return likeness[0][1]


def _joined(text: str) -> str:
    for word, digit in (("one", "1"), ("two", "2"), ("three", "3"), ("four", "4")):
        text = re.sub(rf"\b{word}\b", digit, text.lower())
    return re.sub(r"[^a-z0-9]", "", text)


def progress(words: str, queues: list[dict[str, Any]]) -> str:
    """How far one queue or all of them are."""
    if "blocked" in words or "stuck" in words:
        blocked = [f"{queue['name']}, task {task}" for queue in queues for task in _blocked_tasks(queue)]
        return (
            f"{counted(len(blocked), 'task')} blocked: {listed(blocked[:4])}."
            if blocked
            else "No task is blocked."
        )
    named = find_queue(_QUESTION.sub(" ", words), queues)
    if named is None and re.search(r"\bin (?!the night|the queues)\w+|\bqueue (?!doing|status)\w+", words):
        return f"I do not find that queue. There are {listed([queue['name'] for queue in queues])}."
    at_work = [queue for queue in queues if not queue["stopped"] and queue["done"] < queue["total"]]
    chosen = [named] if named else at_work
    if not chosen:
        return "The night shift has nothing left to do." if queues else "There are no queues."
    lines = [_line(queue) for queue in chosen]
    if len(chosen) == 1:
        return lines[0]
    return f"{counted(len(chosen), 'queue')} at work. {' '.join(lines)}"


def _blocked_tasks(queue: dict[str, Any]) -> list[str]:
    return [str(task.get("task", "?") if isinstance(task, dict) else task) for task in queue["blocked"]]


def _line(queue: dict[str, Any]) -> str:
    running = queue["running"]
    now = f", now: {running['title']}" if running else ", nothing is running right now"
    if queue["done"] >= queue["total"]:
        now = ", so it is finished"
    elif queue["stopped"]:
        now = ", and it is stopped"
    blocked = f", {counted(len(queue['blocked']), 'task')} blocked" if queue["blocked"] else ""
    return f"{queue['name']} has done {queue['done']} of {counted(queue['total'], 'task')}{blocked}{now}."


def shown(queues: list[dict[str, Any]]) -> str:
    """All queues in Markdown."""
    return "\n".join(f"- {_line(queue)}" for queue in queues)


if __name__ == "__main__":
    sys.exit(serve(answer))
