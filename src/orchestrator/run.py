"""A turn while it is being answered: everything that is alive only as long as the program runs.

The turn itself is in the TurnBox. A Run adds the text and the sounds that grow, the times of each stage, and the one
switch that stops everything. After the switch nothing of this run can change the turn any more.
"""

import threading
import time
from collections.abc import Callable
from dataclasses import replace

from orchestrator.agents import Stop, StoppedError
from orchestrator.answer import Answer
from orchestrator.speaker import Speaker
from orchestrator.turns import Sound, Step, Turn, TurnBox
from orchestrator.voice import Spoken

VOICE = "voice"
"""The name of the voice itself in the steps and as a speaker without a job."""

OWN = -1
"""The number of the voice itself among the agents that speak."""


class Run:
    """One turn in progress. Used by the turn's thread, its agents' threads and its speaker."""

    def __init__(
        self, box: TurnBox, turn: Turn, speak: Callable[[str], Spoken], share: Callable[[int], int]
    ) -> None:
        self._box = box
        self.id = turn.id
        self.stop = Stop()
        self.late = False
        """The owner may have gone away: the answer is also news."""
        self.opening = ""
        """Said before the first word of an agent, for an answer that comes out of the blue."""
        self.first_word = threading.Event()
        self._began = time.monotonic()
        self._before = f"{turn.text}\n" if turn.text else ""
        self._answer = Answer()
        self._lock = threading.RLock()
        self.speaker = Speaker(speak if turn.speak else None, self._add_sound, self._no_sound, share)

    @property
    def turn(self) -> Turn:
        """The turn as it is now."""
        return self._box.get(self.id)

    @property
    def text(self) -> str:
        """The answer so far, after what the turn had said before this run."""
        return self._before + self._answer.text if self._answer.text else self._before.rstrip("\n")

    def seconds(self) -> float:
        """How long this run has been going on."""
        return time.monotonic() - self._began

    def change(self, how: Callable[[Turn], Turn], durable: bool = True) -> Turn:
        """As TurnBox.change. Raises StoppedError once the run was stopped."""

        def unless_stopped(turn: Turn) -> Turn:
            if self.stop.is_set:
                raise StoppedError
            return how(turn)

        return self._box.change(self.id, unless_stopped, durable)

    def mark(self, stage: str) -> None:
        """Note when a stage was reached for the first time."""
        number = round(self.seconds() * 1000)

        def add(turn: Turn) -> Turn:
            if any(name == stage for name, _ in turn.marks):
                return turn
            return replace(turn, marks=(*turn.marks, (stage, number)))

        self.change(add, durable=False)

    def say(self, job: int, piece: str) -> None:
        """The agent `job` says the next piece of its answer."""
        with self._lock:
            self._spread(self._answer.piece(job, piece))

    def end_part(self, job: int, reply: str = "") -> None:
        """The agent `job` has finished; `reply` is its whole answer."""
        with self._lock:
            self._spread(self._answer.finish(job, reply))

    def _spread(self, pieces: list[tuple[int, str]]) -> None:
        if not pieces:
            return
        if self.opening:
            opening, self.opening = self.opening, ""
            self._before += opening + "\n"
            self.speaker.line(opening, "answer")
        self.first_word.set()
        self.mark("text")
        text = self.text
        self.change(lambda turn: replace(turn, text=text), durable=False)
        for job, piece in pieces:
            self.speaker.say(job, piece)

    def step(self, agent: str, name: str, state: str, activity: str | None = None) -> None:
        """Show what `agent` does. An activity stays until there is another one."""

        def show(turn: Turn) -> Turn:
            old = next((step for step in turn.steps if step.agent == agent), None)
            new = Step(agent, name, (old.activity if old else "") if activity is None else activity, state)
            if old is None:
                return replace(turn, steps=(*turn.steps, new))
            return replace(turn, steps=tuple(new if step is old else step for step in turn.steps))

        self.change(show, durable=False)

    def _add_sound(self, seconds: float, text: str, kind: str) -> None:
        """Add a finished sound. The turn numbers it, so that there are no gaps, also after a tapped yes."""

        def add(turn: Turn) -> Turn:
            sound = Sound(len(turn.sounds), seconds, text, kind)
            turn = replace(turn, sounds=(*turn.sounds, sound))
            if (
                kind == "question"
                and turn.questions
                and text in (turn.questions[0].text, turn.questions[0].spoken)
            ):
                turn = replace(
                    turn, questions=(replace(turn.questions[0], sound=sound.n), *turn.questions[1:])
                )
            return turn

        try:
            self.mark("sound")
            if kind != "progress":
                self.mark("sound of the answer")
            self.change(add, durable=False)
        except StoppedError:
            self.speaker.drop()

    def _no_sound(self, why: str) -> None:
        try:
            self.change(lambda turn: replace(turn, problem=turn.problem or f"no sound: {why}"), durable=False)
        except StoppedError:
            self.speaker.drop()
