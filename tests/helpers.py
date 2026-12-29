"""What the tests put in the place of the outside world."""

import threading
import time
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from orchestrator.agents import AgentError, Outcome, StoppedError
from orchestrator.conductor import Conductor
from orchestrator.hearing import Heard
from orchestrator.phrases import PhraseBook
from orchestrator.registry import Agent, Registry
from orchestrator.tools import House, Manner, Tools
from orchestrator.turns import Turn, TurnBox
from orchestrator.voice import Spoken

START = datetime(2026, 12, 29, 6, 0, tzinfo=UTC)
IPHONE = "iphone"


class Clock:
    """A clock that goes a millisecond further with every look, and jumps when told to."""

    def __init__(self) -> None:
        self.now = START

    def __call__(self) -> datetime:
        self.now += timedelta(milliseconds=1)
        return self.now

    def jump(self, seconds: float) -> None:
        self.now += timedelta(seconds=seconds)


def agent(agent_id: str, *phrases: str, **values) -> Agent:
    return Agent(agent_id, agent_id.capitalize(), ("false",), f"about {agent_id}", (), phrases, **values)


class World:
    """A conductor with invented agents, a model that says what the test wants, and a voice without sound.

    `answers[agent_id]` is called with (order, watch, stop) and returns an Outcome or a text, or raises.
    `orders` is every order that reached an agent.
    """

    def __init__(self, folder: Path, *agents: Agent) -> None:
        self.folder = folder
        self.clock = Clock()
        self.house = House(Registry(agents), PhraseBook(agents))
        self.answers: dict[str, Callable] = {}
        self.orders: list[tuple[str, object]] = []
        self.model_says: list[str] | Exception | Callable = ['{"ask":[],"say":"Hello."}']
        self.prompts: list[list[dict[str, str]]] = []
        self.hears = ""
        self.sounds_like: str | None = None
        self.likely: list[tuple[str, ...]] = []
        self.spoken: list[str] = []
        self.patience = 1.0
        self.open()

    def open(self) -> None:
        """Start the program: at first, and again after a crash."""
        self.box = TurnBox(self.folder / "turns", self.clock)
        tools = Tools(
            house=lambda: self.house,
            stream=self._stream,
            transcribe=self._transcribe,
            speak=self._speak,
            run_agent=self._run_agent,
            facts=lambda: "",
        )
        manner = Manner(
            self.folder / "recordings", ZoneInfo("Asia/Kolkata"), self.patience, says_one_moment=False
        )
        self.conductor = Conductor(self.box, tools, manner)

    def _transcribe(self, audio: bytes, kind: str, likely) -> Heard:
        self.likely.append(tuple(likely))
        return Heard(self.hears, self.sounds_like if self.sounds_like in likely else None)

    def _speak(self, text: str) -> Spoken:
        self.spoken.append(text)
        return Spoken(b"RIFF", len(text) / 15)

    def _stream(self, messages, schema, timeout_seconds, opened):
        self.prompts.append(messages)
        if isinstance(self.model_says, Exception):
            raise self.model_says
        yield from self.model_says() if callable(self.model_says) else self.model_says

    def _run_agent(self, agent: Agent, order, watch, stop) -> Outcome:
        self.orders.append((agent.id, order))
        made = self.answers[agent.id](order, watch, stop)
        if stop.is_set:
            raise StoppedError
        return made if isinstance(made, Outcome) else Outcome(reply=made)

    def say(self, text: str, session: str = "s", speak: bool = False) -> Turn:
        return self.end(self.begin(text, session, speak))

    def begin(self, *given, **named) -> Turn:
        """As Conductor.say, without waiting for the end."""
        return self.conductor.say(*given, **named)[0]

    def begin_hearing(self, *given, **named) -> Turn:
        return self.conductor.hear(*given, **named)[0]

    def end(self, turn: Turn, seconds: float = 5) -> Turn:
        """The turn when nothing more happens to it."""
        limit = time.monotonic() + seconds
        while time.monotonic() < limit:
            turn = self.box.get(turn.id)
            if not turn.is_live and turn.sounds_complete and turn.id not in self.conductor._runs:
                return turn
            time.sleep(0.002)
        raise AssertionError(f"the turn did not end: {turn}")

    def play_all(self, turn: Turn, device: str = IPHONE) -> None:
        """The device plays every sound of the turn to its end."""
        for sound in turn.sounds:
            self.conductor.ledger.played(turn.id, sound.n, "started", device)
            self.conductor.ledger.played(turn.id, sound.n, "ended", device)


def fails(why: str) -> Callable:
    def run(order, watch, stop):
        raise AgentError(why)

    return run


def waits_for(event: threading.Event, answer: object = "Done.") -> Callable:
    """An agent that answers when the test says so, or ends when it is stopped."""

    def run(order, watch, stop):
        stop.add(event.set)
        event.wait(5)
        return answer

    return run
