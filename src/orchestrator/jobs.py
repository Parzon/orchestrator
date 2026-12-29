"""Ask several agents at the same time, and keep what each of them said.

A job whose request holds {1} waits for the first job and gets its answer in that place. Every job is on disk as
"working" before its program starts and with its reply when it has ended. An agent that fails or hangs only spoils its
own part.
"""

import logging
import re
import threading
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass, replace
from typing import Any

from orchestrator.agents import AgentError, Order, Outcome, Stop, StoppedError
from orchestrator.decision import MOST_REQUEST_CHARACTERS, RESULT_REFERENCE, Task
from orchestrator.questions import make_question
from orchestrator.registry import Agent
from orchestrator.run import Run
from orchestrator.turns import Job, Question, Turn, TurnBox

type RunAgent = Callable[[Agent, Order, Callable[[str, str], None], Stop], Outcome]
"""run_agent(agent, order, watch, stop), see `agents.run_agent`."""

_PROGRAM_ERROR = re.compile(r"^says: [\w.]*(Error|Exception|Interrupt)\b")

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class JobRunner:
    """Runs the jobs of turns. `find` gives the agent with an id, or None when it is not in the registry any more."""

    box: TurnBox
    find: Callable[[str], Agent | None]
    run_agent: RunAgent

    def run_all(self, run: Run, context: str) -> None:
        """Run every job of the turn that has not ended yet, and return when all have. Raises StoppedError.

        Questions are added to the turn; the caller asks them.
        """
        jobs = run.turn.jobs
        ended = [threading.Event() for _ in jobs]
        for number, job in enumerate(jobs):
            if job.state in ("done", "failed"):
                ended[number].set()
                run.end_part(number, job.reply)
        threads = [
            threading.Thread(
                target=self._one, args=(run, number, ended, context), name=f"job-{number}", daemon=True
            )
            for number in range(len(jobs))
            if not ended[number].is_set()
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        if run.stop.is_set:
            raise StoppedError

    def run_confirmed(self, run: Run, question: Question) -> None:
        """Do what the owner has agreed to. `turn.doing` is on disk already, so this is never begun twice."""
        order = Order(question.request, question.said, question.context, question.action, question.key)
        self._ask(run, question.job, question.agent, order)

    def _one(self, run: Run, number: int, ended: list[threading.Event], context: str) -> None:
        try:
            request = self._filled(run, number, ended)
            turn = run.turn
            order = Order(
                request, turn.heard, context, None, f"{run.id}-{number}", turn.jobs[number].answering
            )
            self._ask(run, number, turn.jobs[number].agent, order)
        except StoppedError:
            return
        except Exception:
            log.exception("job %s of turn %s", number, run.id)
            with suppress(StoppedError):
                self._failed(run, number, "Something went wrong in my own program. The log says what.")
        finally:
            ended[number].set()

    def _filled(self, run: Run, number: int, ended: list[threading.Event]) -> str:
        """The request with the results of earlier jobs in their places, once these have ended."""
        request = run.turn.jobs[number].request
        for reference in RESULT_REFERENCE.finditer(request):
            ended[int(reference.group(1)) - 1].wait()
        jobs = run.turn.jobs
        filled = RESULT_REFERENCE.sub(lambda found: jobs[int(found.group(1)) - 1].reply, request)
        return filled[:MOST_REQUEST_CHARACTERS]

    def _ask(self, run: Run, number: int, agent_id: str, order: Order) -> None:
        agent = self.find(agent_id)
        if agent is None:
            self._failed(run, number, f"The agent {agent_id} is not there any more.")
            return

        def watch(kind: str, text: str) -> None:
            if kind == "activity":
                run.step(agent.id, agent.name, "working", text)
            else:
                run.say(number, text)

        run.change(lambda turn: _with_job(turn, number, state="working"))
        run.step(agent.id, agent.name, "working", "")
        try:
            outcome = self.run_agent(agent, order, watch, run.stop)
        except AgentError as error:
            log.warning("turn %s: %s %s", run.id, agent.id, error)
            why = "ran into a problem" if _PROGRAM_ERROR.match(str(error)) else str(error)
            doubt = " I do not know whether it was done; please check." if order.confirmed else ""
            self._failed(run, number, f"{agent.name} {why}".rstrip(".") + "." + doubt, agent)
            return
        if outcome.question:
            self._add_question(run, number, agent, order, outcome)
            return
        reply = outcome.reply.strip()
        ended: dict[str, Any] = {
            "reply": reply,
            "show": outcome.show,
            "expects_seconds": outcome.expects_seconds,
        }
        run.change(lambda turn: _with_job(turn, number, state="done", over=True, **ended))
        run.step(agent.id, agent.name, "done")
        run.end_part(number, reply)

    def _add_question(self, run: Run, number: int, agent: Agent, order: Order, outcome: Outcome) -> None:
        question = make_question(outcome, number, agent.id, order, self.box.clock())

        def ask(turn: Turn) -> Turn:
            turn = _with_job(turn, number, state="confirm", over=True)
            return replace(turn, questions=(*turn.questions, question))

        run.change(ask)
        run.step(agent.id, agent.name, "confirm", question.text)
        run.end_part(number)

    def _failed(self, run: Run, number: int, sentence: str, agent: Agent | None = None) -> None:
        run.change(lambda turn: _with_job(turn, number, state="failed", reply=sentence, over=True))
        if agent is not None:
            run.step(agent.id, agent.name, "failed")
        run.end_part(number, sentence)


def _with_job(turn: Turn, number: int, state: str, over: bool = False, **values: Any) -> Turn:
    """`turn` with one job changed. `over`: the action that the owner agreed to has ended too, in the same step."""
    job = replace(turn.jobs[number], **{"state": state, "reply": "", "show": "", **values})
    jobs = (*turn.jobs[:number], job, *turn.jobs[number + 1 :])
    return replace(turn, jobs=jobs, doing=None if over else turn.doing)


def jobs_of(tasks: tuple[Task, ...]) -> tuple[Job, ...]:
    """The jobs for what was decided."""
    return tuple(Job(task.agent, task.request, answering=task.answering) for task in tasks)


def apart(
    tasks: tuple[Task, ...], is_slow: Callable[[str], bool]
) -> tuple[tuple[Task, ...], list[tuple[Task, ...]]]:
    """What is answered now, and what goes to the background, each as a list of tasks that belong together.

    Tasks that use each other's results stay together; when one of them is slow, all of them are background work.
    """
    if not any(is_slow(task.agent) for task in tasks):
        return tasks, []
    if any(RESULT_REFERENCE.search(task.request) for task in tasks):
        return (), [tasks]
    return tuple(t for t in tasks if not is_slow(t.agent)), [(t,) for t in tasks if is_slow(t.agent)]
