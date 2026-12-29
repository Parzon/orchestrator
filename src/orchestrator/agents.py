"""Run one agent: a program that reads one JSON object and prints one JSON object per line. See docs/agents.md.

The program is started from the registry's list of arguments, never through a shell, in a process group of its own, so
that stopping it also stops what it has started.
"""

import json
import logging
import os
import signal
import subprocess
import threading
from collections.abc import Callable, Mapping
from contextlib import suppress
from dataclasses import dataclass
from typing import Any

from orchestrator.registry import Agent

MOST_REPLY = 20_000
MOST_ACTIVITY = 120
MOST_QUESTION = 300
MOST_EXPECTED_SECONDS = 600
MOST_LINE_BYTES = 1024 * 1024
END_SECONDS = 2.0

log = logging.getLogger(__name__)


class AgentError(Exception):
    """The agent gave no answer. str() says why in one sentence, fit to be spoken after the agent's name."""


class StoppedError(Exception):
    """The run was stopped from outside."""


@dataclass(frozen=True)
class Order:
    """What an agent reads. `confirmed` is the agent's own name of an action the owner has just agreed to. `turn` is
    the same when the same request is made again after a crash: an agent that saves something uses it as its key.
    `answering`: these are the owner's next words after a reply that expected some."""

    request: str
    said: str
    context: str = ""
    confirmed: str | None = None
    turn: str = ""
    answering: bool = False


@dataclass(frozen=True)
class Outcome:
    """How a run ended: with a reply, or with a question that must be answered before anything is done.

    `expects_seconds`: for so long the owner's next words belong to this agent.
    """

    reply: str = ""
    show: str = ""
    question: str = ""
    action: str = ""
    tap: bool = True
    expects_seconds: float = 0


class Stop:
    """Stops whatever is registered with it, now and later. Safe to use from any thread."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._actions: dict[int, Callable[[], None]] = {}
        self._next = 0
        self.is_set = False

    def set(self) -> None:
        """Run every registered action once."""
        with self._lock:
            self.is_set = True
            actions, self._actions = list(self._actions.values()), {}
        for action in actions:
            action()

    def add(self, action: Callable[[], None]) -> Callable[[], None]:
        """Register `action`; when stopped already it runs at once. Returns a function that takes it back."""
        with self._lock:
            number, self._next = self._next, self._next + 1
            if not self.is_set:
                self._actions[number] = action
        if self.is_set:
            action()

        def remove() -> None:
            with self._lock:
                self._actions.pop(number, None)

        return remove


def run_agent(
    agent: Agent, order: Order, watch: Callable[[str, str], None], stop: Stop, environment: Mapping[str, str]
) -> Outcome:
    """Ask `agent` and wait. `watch` gets ("activity", text) and ("text", next piece) as they come.

    Raises AgentError when it cannot be started, takes longer than its time, or ends without a reply or a question;
    StoppedError when `stop` was set. A question ends the run even if the program would go on.
    """
    try:
        program = subprocess.Popen(
            list(agent.command),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env={**environment, "CUDA_VISIBLE_DEVICES": ""},
            start_new_session=True,
        )
    except OSError as error:
        raise AgentError("cannot be started") from error
    late = threading.Event()

    def give_up() -> None:
        late.set()
        _end(program)

    timer = threading.Timer(agent.timeout_seconds, give_up)
    timer.daemon = True
    timer.start()
    forget = stop.add(lambda: _end(program))
    errors: list[bytes] = []
    assert program.stdin and program.stdout and program.stderr  # they are pipes, see above
    error_reader = threading.Thread(target=lambda: errors.append(program.stderr.read(8192)), daemon=True)  # type: ignore[union-attr]
    error_reader.start()
    outcome = None
    try:
        _hand_over(program, order)
        outcome = _listen(program, watch)
    finally:
        timer.cancel()
        forget()
        if outcome is not None and not stop.is_set:
            threading.Thread(target=_see_off, args=(program, error_reader), daemon=True).start()
        else:
            _see_off(program, error_reader)
    if stop.is_set:
        raise StoppedError
    if outcome is not None:
        return outcome
    if late.is_set():
        raise AgentError(f"did not answer within {agent.timeout_seconds:g} seconds")
    raise AgentError(_reason(b"".join(errors)))


def _hand_over(program: "subprocess.Popen[bytes]", order: Order) -> None:
    assert program.stdin
    message = {
        "request": order.request,
        "said": order.said,
        "context": order.context,
        "confirmed": order.confirmed,
        "turn": order.turn,
        "answering": order.answering,
    }
    try:
        program.stdin.write(json.dumps(message).encode() + b"\n")
        program.stdin.close()
    except BrokenPipeError:
        return  # it ended early; its standard error says why


def _listen(program: "subprocess.Popen[bytes]", watch: Callable[[str, str], None]) -> Outcome | None:
    assert program.stdout
    while line := program.stdout.readline(MOST_LINE_BYTES):
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if not isinstance(event, dict):
            continue
        if isinstance(event.get("reply"), str):
            show = event.get("show")
            shown = show[:MOST_REPLY] if isinstance(show, str) else ""
            return Outcome(
                event["reply"][:MOST_REPLY], shown, expects_seconds=_expected(event.get("expects"))
            )
        if "confirm" in event:
            return _question(event["confirm"])
        if isinstance(event.get("text"), str):
            watch("text", event["text"])
        elif isinstance(event.get("activity"), str):
            watch("activity", " ".join(event["activity"].split())[:MOST_ACTIVITY])
    return None


def _expected(value: Any) -> float:
    """The seconds of {"for_seconds": 90}, at most MOST_EXPECTED_SECONDS; 0 for anything else."""
    seconds = value.get("for_seconds") if isinstance(value, dict) else None
    if isinstance(seconds, bool) or not isinstance(seconds, int | float) or not seconds > 0:
        return 0
    return float(min(seconds, MOST_EXPECTED_SECONDS))


def _question(value: Any) -> Outcome:
    """A question without an id or a text cannot be answered; without a clear `"tap": false` it needs a tap."""
    if not isinstance(value, dict):
        raise AgentError("asked a question that cannot be read")
    action, text = value.get("id"), value.get("text")
    if not isinstance(action, str) or not action or not isinstance(text, str) or not text.strip():
        raise AgentError("asked a question that cannot be read")
    return Outcome(
        question=" ".join(text.split())[:MOST_QUESTION], action=action, tap=value.get("tap") is not False
    )


def _reason(errors: bytes) -> str:
    lines = errors.decode("utf-8", errors="replace").strip().splitlines()
    return f"says: {lines[-1][:200]}" if lines else "gave no answer"


def _see_off(program: "subprocess.Popen[bytes]", error_reader: threading.Thread) -> None:
    """Let the program end by itself for a moment, then end what is left of it."""
    try:
        program.wait(END_SECONDS)
    except subprocess.TimeoutExpired:
        log.warning("%s did not end after its answer", program.args)
    _end(program)
    error_reader.join(1)
    for pipe in (program.stdin, program.stdout, program.stderr):
        _close(pipe)


def _end(program: "subprocess.Popen[bytes]") -> None:
    """End the program and everything it started: asked first, then by force."""
    for sign in (signal.SIGTERM, signal.SIGKILL):  # the second also for a child that ignored the first
        with suppress(ProcessLookupError, PermissionError):
            os.killpg(program.pid, sign)
        with suppress(subprocess.TimeoutExpired):
            program.wait(END_SECONDS)


def _close(pipe: Any) -> None:
    try:
        pipe.close()
    except OSError:
        return
