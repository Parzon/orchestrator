"""After a crash or a power cut: finish what had not reached an agent yet, and tell the owner about the rest.

Nothing is sent to an agent a second time by itself: it may have done half of its work. Such work is "lost"; an action
the owner had agreed to is "unknown", because nobody knows whether it was done. Everything found here becomes news,
because the owner may have gone away.
"""

import logging
from dataclasses import replace
from datetime import timedelta
from typing import Any

from orchestrator.conductor import Conductor
from orchestrator.run import OWN, Run
from orchestrator.turns import Turn, as_news, read_time

MOST_ATTEMPTS = 2
STILL_WANTED_MINUTES = 15
"""A question older than this is not answered any more; work in the background is."""

log = logging.getLogger(__name__)


def resume(conductor: Conductor) -> int:
    """Take up every turn that was cut off. Called once, before the first request. Returns how many go on."""
    count = 0
    conductor.remove_strays()
    for turn in conductor.box.recent():
        if turn.is_live:
            count += _resume(conductor, turn)
        else:
            _tell_later(conductor, turn)
    return count


def _tell_later(conductor: Conductor, turn: Turn) -> None:
    """An answer or a question that was ready when the server stopped, and that no device had begun to play, becomes
    news. Sounds that were not finished are made again."""
    box = conductor.box
    is_recent = box.clock() - read_time(turn.at) <= timedelta(minutes=STILL_WANTED_MINUTES)
    has_words = bool(turn.text or turn.questions) and turn.state != "stopped"
    is_unheard = turn.speak and turn.played_at is None and has_words and is_recent
    if turn.sounds_complete:
        if is_unheard and turn.news is None:
            box.change(turn.id, lambda t: as_news(t, box.next_news_number()))
        return
    if not is_unheard:
        box.change(turn.id, lambda t: replace(t, sounds_complete=True))
        return
    _read_out(conductor, box.change(turn.id, lambda t: as_news(t, box.next_news_number())))


def _read_out(conductor: Conductor, turn: Turn) -> None:
    """Make all sounds of a turn that has ended. A question is added by the end of the run, as always."""
    part = 0 if len(turn.jobs) == 1 else OWN

    def go(run: Run) -> None:
        run.first_word.set()
        run.speaker.say(part, turn.text)

    questions = tuple(replace(question, sound=None) for question in turn.questions)
    silent = replace(turn, sounds=(), sounds_complete=False, questions=questions)
    conductor.begin(conductor.box.change(turn.id, lambda _: silent), go)


def _resume(conductor: Conductor, turn: Turn) -> bool:
    if turn.doing is not None:
        words = f"The server stopped while I was doing this: {turn.doing.text} I do not know whether it was done. Please check."
        return _give_up(conductor, turn, words, "unknown")
    age = conductor.box.clock() - read_time(turn.at)
    if turn.kind == "turn" and age > timedelta(minutes=STILL_WANTED_MINUTES):
        return _give_up(
            conductor,
            turn,
            f"The server was off. You had asked: {_quoted(turn)} Ask again if you still want it.",
        )
    if turn.attempts + 1 >= MOST_ATTEMPTS:
        return _give_up(conductor, turn, f"The server stopped twice while I was at this: {_quoted(turn)}")
    if turn.state == "hearing" and not conductor.recording(turn.id).exists():
        return _give_up(conductor, turn, "The server stopped while you were speaking. Please say it again.")
    cut_off = any(job.state == "working" for job in turn.jobs)
    jobs = tuple(
        replace(job, state="failed", reply=_cut_off(conductor, job.agent)) if job.state == "working" else job
        for job in turn.jobs
    )
    lost = "lost" if cut_off else ""
    fresh: dict[str, Any] = {"jobs": jobs, "lost": lost, "text": "", "sounds": (), "sounds_complete": False}
    again = conductor.box.change(turn.id, lambda t: replace(t, attempts=t.attempts + 1, **fresh))

    def go_on(run: Run) -> None:
        run.late = True
        if again.state == "hearing":
            conductor.listen(run)
        elif not again.jobs:
            conductor.answer(run)
        elif again.kind == "work":
            conductor.work(run)
        else:
            conductor.do_jobs(run)

    log.info("turn %s goes on after a restart", turn.id)
    conductor.begin(again, go_on)
    return True


def _quoted(turn: Turn) -> str:
    return turn.heard.rstrip(".?! ")[:200] + "."


def _cut_off(conductor: Conductor, agent_id: str) -> str:
    agent = conductor.agent(agent_id)
    return f"{agent.name if agent else agent_id} was cut off when the server stopped. Ask again if you still want it."


def _give_up(conductor: Conductor, turn: Turn, words: str, lost: str = "lost") -> bool:
    log.warning("turn %s was cut off and is not taken up again", turn.id)
    conductor.recording(turn.id).unlink(missing_ok=True)
    text = " ".join(words.split())

    def fail(turn: Turn) -> Turn:
        steps = tuple(
            replace(s, state="failed") if s.state in ("waiting", "working") else s for s in turn.steps
        )
        ended = replace(turn, state="failed", lost=lost, doing=None, questions=(), text=text, steps=steps)
        ended = replace(ended, problem="cut off when the server stopped")
        return as_news(ended, conductor.box.next_news_number())

    _read_out(conductor, conductor.box.change(turn.id, fail))
    return False
