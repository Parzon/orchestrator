"""Decide who answers with the language model, without letting the owner wait for a model that is busy.

The model is shared with everything else on this server and has no priority: a question can stand in line for minutes.
So the call runs in a thread of its own, and after `patience_seconds` without a first word the caller is told.
"""

import queue
import threading
from collections.abc import Callable, Sequence
from typing import Any, Protocol

from orchestrator.agents import Stop, StoppedError
from orchestrator.decision import Decision, DecisionReader, answer_schema
from orchestrator.registry import Agent

LONGEST_WAIT_SECONDS = 600.0


class Stream(Protocol):
    """How the model is asked: see `Model.stream`."""

    def __call__(
        self,
        messages: Sequence[dict[str, str]],
        schema: dict[str, Any],
        timeout_seconds: float,
        opened: Callable[[Callable[[], None]], None],
    ) -> Any:
        """The pieces of the answer, one after the other."""


def choose(
    stream: Stream,
    messages: Sequence[dict[str, str]],
    agents: Sequence[Agent],
    said: str,
    say: Callable[[str], None],
    busy: Callable[[], Decision | None],
    patience_seconds: float,
    stop: Stop,
) -> Decision:
    """The model's decision. `say` gets its own answer piece by piece, as it is written.

    When there is no first word after `patience_seconds`, `busy` is called once: it may return a decision made without
    the model, which is taken, or None to go on waiting. Raises ModelError, ValueError for an answer that cannot be
    used, and StoppedError.
    """
    pieces: queue.Queue[str | BaseException | None] = queue.Queue()
    end = Stop()

    def end_early() -> None:
        end.set()
        pieces.put(StoppedError())

    def can_be_closed(close: Callable[[], None]) -> None:
        end.add(close)

    forget = stop.add(end_early)

    def ask() -> None:
        try:
            for piece in stream(messages, answer_schema(agents), LONGEST_WAIT_SECONDS, can_be_closed):
                pieces.put(piece)
            pieces.put(None)
        except Exception as error:  # noqa: BLE001  handed over to the waiting thread, which raises it
            pieces.put(error)

    threading.Thread(target=ask, name="model", daemon=True).start()
    try:
        try:
            piece = pieces.get(timeout=patience_seconds)
        except queue.Empty:
            instead = busy()
            if instead is not None:
                return instead
            piece = pieces.get()
        reader = DecisionReader()
        while piece is not None:
            if isinstance(piece, BaseException):
                raise piece
            own_words = reader.feed(piece)
            if own_words:
                say(own_words)
            piece = pieces.get()
        return reader.decision(agents, said)
    finally:
        forget()
        end.set()
