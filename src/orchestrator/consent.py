"""Take the owner's yes or no, exactly once.

An action that waits for the owner is a Question inside a turn, on disk. `take` removes it before anything begins, and
in the same step notes in the turn that does it (`doing`) what is going to happen. Without that note `Conductor` does
not begin, and after a crash the note says that nobody knows whether it was done. There is no other way to an action.
"""

from collections.abc import Callable
from dataclasses import dataclass, replace
from typing import Any

from orchestrator.builtin import begins_with_stop
from orchestrator.ledger import Ledger
from orchestrator.questions import (
    SHORT_QUESTION,
    Speech,
    is_nearly_no,
    is_no,
    is_open,
    is_unclear,
    is_yes,
    new_id,
    spoken_yes_counts,
)
from orchestrator.turns import Question, Turn, TurnBox


class NotOpenError(ValueError):
    """This question cannot be answered (any more). str() says why, for the owner."""


@dataclass(frozen=True)
class Reply:
    """What the owner's words mean for the open question. `what`: "yes" and "no"; "again": a yes that may have been
    meant for something else, so the question is asked once more; "short": words that are neither, asked once more in
    short; "unclear": neither for the second time, which counts as no; "tap": it needs the button.
    """

    what: str
    question: Question


class Consent:
    """The only place that takes questions out of turns."""

    def __init__(self, box: TurnBox, ledger: Ledger) -> None:
        self._box = box
        self._ledger = ledger

    def take(self, turn_id: str, question_id: str, yes: bool) -> Question:
        """The owner has pressed a button in this turn. Raises NotOpenError, also when it is pressed twice."""
        taken: list[Question] = []

        def answer(turn: Turn) -> Turn:
            question = self._checked(turn, question_id)
            taken.append(question)
            jobs = tuple(
                replace(job, state="working" if yes else "stopped") if number == question.job else job
                for number, job in enumerate(turn.jobs)
            )
            steps = tuple(
                replace(step, activity="", state="working" if yes else "stopped")
                if step.agent == question.agent
                else step
                for step in turn.steps
            )
            doing = question if yes else None
            values: dict[str, Any] = {
                "questions": turn.questions[1:],
                "jobs": jobs,
                "steps": steps,
                "doing": doing,
            }
            values["state"] = "working"
            values["answered"] = (*turn.answered, (question_id, yes))
            return replace(turn, sounds_complete=False, **values)

        self._box.change(turn_id, answer)
        return taken[0]

    def hear(self, turn: Turn, speech: Speech | None, is_request: Callable[[str], bool]) -> Reply | None:
        """What was said in `turn`, as an answer to the question that is open in this session.

        None when nothing is open or when it is something else: a longer sentence, or words for which `is_request` is
        true. Then the question stays open. Except for "tap", everything that was open moves to `turn`: first out of
        the old turn, then into this one. Power that goes in between means that nothing is done.
        """
        found = self._asked(turn)
        if found is None:
            return None
        old, is_last = found
        question = old.questions[0]
        what = self._meaning(turn.heard, old, speech, is_last, is_request)
        if what is None:
            return None
        if what != "tap":
            self._move(old, turn, what)
        return Reply(what, question)

    def is_asked(self, turn: Turn) -> bool:
        """Whether the last thing said in this session was a question that waits for yes or no."""
        found = self._asked(turn)
        return found is not None and found[1]

    def _asked(self, turn: Turn) -> tuple[Turn, bool] | None:
        """The turn with the newest open question of this session, and whether nothing was said since."""
        earlier = self._ledger.before(turn)
        now = self._box.clock()
        asked = [t for t in earlier if t.state == "confirm" and t.questions and is_open(t.questions[0], now)]
        if not asked:
            return None
        old = max(asked, key=lambda t: t.questions[0].asked_at)
        since = old.questions[0].asked_at
        return old, not any(t.at > since for t in earlier if t.id != old.id and t.kind == "turn")

    def _meaning(
        self, said: str, asked: Turn, speech: Speech | None, is_last: bool, is_request: Callable[[str], bool]
    ) -> str | None:
        question, now = asked.questions[0], self._box.clock()
        if is_yes(said):
            if question.tap:
                return "tap"
            return "yes" if is_last and spoken_yes_counts(asked, now, speech) else "again"
        is_other = not is_last or is_request(said) or not is_unclear(said, question, now, speech)
        is_stop = begins_with_stop(said) and not is_request(said)
        if is_no(said) or is_stop or (not is_other and is_nearly_no(said)):
            return "no"
        if is_other:
            return None
        return "tap" if question.tap else "unclear" if question.unclear else "short"

    def _move(self, old: Turn, turn: Turn, what: str) -> None:
        """Take the questions out of `old` and let `turn` go on with them as `what` says."""
        question = old.questions[0]
        self._box.change(old.id, lambda t: _emptied(self._still_open(t, question.id)))
        asks = what in ("again", "short")
        again = replace(
            question,
            id=new_id(),
            sound=None,
            heard_at=None,
            heard_on="",
            asked_at=self._box.now(),
            unclear=question.unclear + (what == "short"),
            spoken=SHORT_QUESTION if what == "short" else "",
        )
        state = "confirm" if asks else "working" if what == "yes" else "stopped"
        jobs = tuple(
            replace(job, show="", state=state if number == question.job else job.state)
            for number, job in enumerate(old.jobs)
        )
        moved: dict[str, Any] = {
            "questions": (again, *old.questions[1:]) if asks else old.questions[1:],
            "jobs": jobs,
            "steps": tuple(step for step in old.steps if step.state == "confirm"),
            "doing": question if what == "yes" else None,
            "state": "working",
        }
        self._box.change(turn.id, lambda t: replace(t, **moved))

    def _checked(self, turn: Turn, question_id: str) -> Question:
        self._still_open(turn, question_id)
        question = turn.questions[0]
        if not is_open(question, self._box.clock()):
            raise NotOpenError("this question is too old; please ask again")
        return question

    def _still_open(self, turn: Turn, question_id: str) -> Turn:
        if turn.state != "confirm" or not turn.questions or turn.questions[0].id != question_id:
            raise NotOpenError("this question is not open any more")
        return turn


def _emptied(turn: Turn) -> Turn:
    """A turn whose questions went to a later one."""
    steps = tuple(replace(step, state="done") if step.state == "confirm" else step for step in turn.steps)
    return replace(turn, questions=(), steps=steps, state="done", sounds_complete=True)
