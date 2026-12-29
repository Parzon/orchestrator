"""Answer the owner: the way of a turn from what was said to the last sound.

Every turn has a thread of its own. What it is about to do is on disk before it does it, so that `recovery` can tell
after a crash what was going on. An action that needs the owner's yes begins in exactly one place, `_do_confirmed`,
and only when `Consent` has noted it in the turn.
"""

import hashlib
import logging
import threading
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from orchestrator.agents import StoppedError
from orchestrator.builtin import begins_with_stop, find_builtin, spoken_date, spoken_help, spoken_time
from orchestrator.consent import Consent, NotOpenError
from orchestrator.deciding import Decider
from orchestrator.decision import Decision, Task
from orchestrator.files import write_atomically
from orchestrator.hearing import likely_phrases, understood
from orchestrator.jobs import JobRunner, apart, jobs_of
from orchestrator.ledger import Ledger
from orchestrator.model import ModelError
from orchestrator.questions import Speech
from orchestrator.registry import Agent
from orchestrator.run import OWN, VOICE, Run
from orchestrator.speaker import EVERYTHING
from orchestrator.tools import Manner, Tools
from orchestrator.turns import Question, Step, Turn, TurnBox, as_news
from orchestrator.voice import VoiceError

MOST_CHARACTERS = 4000
MOST_LIVE = 8
SENTENCES_ALONE = 2
SENTENCES_TOGETHER = 1
"""How much is spoken of one agent's answer: alone or with one other, and together with several."""

MOST_WORK_AT_ONCE = 3
LATE_SECONDS = 25
"""An answer that takes longer is also news: the owner may have put the phone away."""

FIRST_FILLER_SECONDS = 0.7
NEXT_FILLER_SECONDS = 4.0
FILLER_EVERY_SECONDS = 10.0
"""While there is no word of the answer: "One moment", then what the agent is doing, then that again now and then."""

log = logging.getLogger(__name__)


class RequestError(ValueError):
    """The request cannot be done. str() says why, for the owner."""


class BusyError(Exception):
    """Too much is going on at once."""


class Conductor:
    """All turns in progress. May be used by several threads at once."""

    def __init__(self, box: TurnBox, tools: Tools, manner: Manner) -> None:
        self.box = box
        self.ledger = Ledger(box)
        self._consent = Consent(box, self.ledger)
        self._tools = tools
        self._manner = manner
        self._runs: dict[str, Run] = {}
        self._lock = threading.Lock()
        self._work_room = threading.BoundedSemaphore(MOST_WORK_AT_ONCE)
        self._decider = Decider(box, self.ledger, tools, manner)
        self._jobs = JobRunner(box, self.agent, tools.run_agent)

    # What the owner can do

    def say(self, text: str, session: str, speak: bool, key: str = "") -> tuple[Turn, bool]:
        """Begin a turn with typed text. Raises RequestError for a bad text, BusyError when too much is going on.

        `key` is the client's own name for this request. Sent again, because the answer was lost on the way, it gives
        the same turn and False, and nothing is done twice. Raises OtherContentError when the content is another.
        """
        heard = " ".join(text.split())
        if not heard:
            raise RequestError("there is no text")
        if len(heard) > MOST_CHARACTERS:
            raise RequestError(f"the text is longer than {MOST_CHARACTERS} characters")
        content = _hash(session, heard.encode("utf-8", errors="replace"))
        if self.box.with_key(key, content) is None:
            self._check_room()
        turn, is_new = self.box.start_once(session, "thinking", key, content, heard=heard, speak=speak)
        if is_new:
            self.begin(turn, self.answer)
        return turn, is_new

    def hear(
        self,
        audio: bytes,
        content_type: str,
        session: str,
        speak: bool,
        speech: Speech | None = None,
        key: str = "",
    ) -> tuple[Turn, bool]:
        """Begin a turn with a recording. It is on disk until it was transcribed, and then removed.

        `speech` says when and to which device the owner began to speak. Without it a spoken yes never counts. `key` as
        for `say`.
        """
        if not audio:
            raise RequestError("there is no sound")
        content = _hash(session, audio)
        known = self.box.with_key(key, content)
        if known is not None:
            return known, False
        self._check_room()
        turn_id = self.box.new_id()
        self._manner.recordings.mkdir(parents=True, exist_ok=True, mode=0o700)
        write_atomically(self.recording(turn_id), content_type.encode() + b"\n" + audio)
        turn, is_new = self.box.start_once(session, "hearing", key, content, turn_id=turn_id, speak=speak)
        if is_new:
            self.begin(turn, lambda run: self.listen(run, speech))
        else:
            self.recording(turn_id).unlink()
        return turn, is_new

    def confirm(self, turn_id: str, question_id: str, yes: bool) -> Turn:
        """The owner has pressed a button. The same button for the same question again changes nothing: the first answer
        may have been lost on the way. Raises NotOpenError when this question is not open (any more)."""
        try:
            question = self._consent.take(turn_id, question_id, yes)
        except NotOpenError:
            if (question_id, yes) in self.box.get(turn_id).answered:
                return self.box.get(turn_id)
            raise
        self.begin(self.box.get(turn_id), lambda run: self._after_reply(run, question, yes))
        return self.box.get(turn_id)

    def stop(self, turn_id: str) -> Turn:
        """End a turn: its agents, its call to the model, its sounds and its questions. Twice is the same as once."""
        run = self._runs.get(turn_id)
        if run is not None:
            run.stop.set()
            run.speaker.drop()
        return self.box.change(turn_id, _stopped)

    # The life of a run

    def begin(self, turn: Turn, how: Callable[[Run], None]) -> None:
        """Go on with `turn` in a thread of its own. Every way this can end leaves the turn in a final state.

        When an earlier run of the same turn is still making its last sounds, it is cut short first.
        """
        run = Run(self.box, turn, self._tools.speak, lambda part: self._share(turn.id, part))
        with self._lock:
            earlier = self._runs.get(turn.id)
            self._runs[turn.id] = run
        if earlier is not None:
            earlier.speaker.drop()
        threading.Thread(target=self._whole, args=(run, how), name=f"turn-{turn.id}", daemon=True).start()

    def _check_room(self) -> None:
        live = [
            turn
            for turn in (run.turn for run in list(self._runs.values()))
            if turn.kind == "turn" and turn.is_live
        ]
        if len(live) >= MOST_LIVE:
            raise BusyError("too many questions at once, one moment")

    def _whole(self, run: Run, how: Callable[[Run], None]) -> None:
        if run.turn.kind == "turn":
            threading.Thread(target=self._fill_silence, args=(run,), name="silence", daemon=True).start()
        try:
            how(run)
            self._close(run)
        except StoppedError:
            self.box.change(run.id, _stopped)
        except Exception:
            log.exception("turn %s ended with an error", run.id)
            self._fail(run, "Something went wrong in my own program. The log says what.", "internal error")
        finally:
            run.first_word.set()
            run.speaker.finish()
            with self._lock:
                is_last = self._runs.get(run.id) is run
                if is_last:
                    del self._runs[run.id]
            if is_last:
                self.box.change(run.id, lambda turn: replace(turn, sounds_complete=True))

    # From sound to an answer

    def recording(self, turn_id: str) -> Path:
        """Where the recording of a turn is until it was transcribed."""
        return self._manner.recordings / turn_id

    def remove_strays(self) -> None:
        """Remove recordings that belong to no turn: the power went before the turn was written. Called at the start."""
        folder = self._manner.recordings
        waiting = {turn.id for turn in self.box.recent() if turn.state == "hearing"}
        for path in folder.iterdir() if folder.is_dir() else ():
            if path.name not in waiting:
                path.unlink()

    def listen(self, run: Run, speech: Speech | None = None) -> None:
        """Turn the recording into text, remove it, and answer."""
        path = self.recording(run.id)
        run.step(VOICE, "Voice", "working", "Listening")
        is_asked = self._consent.is_asked(run.turn)
        likely = likely_phrases(is_asked, self.ledger.waiting_agent(run.turn) is not None)
        try:
            content_type, _, audio = path.read_bytes().partition(b"\n")
            written = self._tools.transcribe(audio, content_type.decode(), likely)
        except (OSError, VoiceError) as error:
            path.unlink(missing_ok=True)
            self._fail(run, "I could not hear that.", str(error))
            return
        heard = understood(written, is_asked, self._is_request)[:MOST_CHARACTERS]
        before = "" if heard == written.text else written.text[:MOST_CHARACTERS]
        run.change(lambda turn: replace(turn, heard=heard, written=before, state="thinking"))
        path.unlink(missing_ok=True)
        run.mark("heard")
        if not heard:
            run.end_part(OWN, "I did not hear anything.")
            return
        self.answer(run, speech or Speech(datetime.min.replace(tzinfo=UTC), ""))

    def answer(self, run: Run, speech: Speech | None = None) -> None:
        """Find out what is wanted: a yes or no, something the voice knows by itself, then who can answer.

        `speech` is None when the text was typed.
        """
        turn = run.turn
        reply = self._consent.hear(turn, speech, self._is_request)
        if reply is not None and reply.what in ("yes", "no"):
            self._after_reply(run, reply.question, reply.what == "yes")
            return
        if reply is not None:
            if reply.what == "tap":
                run.end_part(OWN, "This needs a tap on the screen.")
            if reply.what == "unclear":
                self._after_reply(run, reply.question, False, "I did not understand, so I take it as a no.")
            return
        name = find_builtin(turn.heard) or self._loose_stop(turn.heard)
        if name is not None:
            run.mark("decided")
            run.end_part(OWN, self._builtin(turn, name))
            return
        try:
            decision = self._decider.decide(run, turn)
        except ModelError as error:
            words = "I cannot reach the language model, so I only understand fixed questions at the moment."
            self._fail(run, words, str(error))
        except ValueError as error:
            self._fail(run, "I did not get that. Please say it again.", str(error))
        else:
            self.carry_out(run, decision)

    def carry_out(self, run: Run, decision: Decision) -> None:
        """Do what was decided: answer, ask agents now, or let them work in the background."""
        run.mark("decided")
        if not decision.tasks:
            run.end_part(OWN, decision.say)
            return

        def is_slow(agent_id: str) -> bool:
            agent = self.agent(agent_id)
            return agent is not None and agent.slow

        now, later = apart(decision.tasks, is_slow)
        turn = run.change(
            lambda turn: replace(turn, state="working", jobs=jobs_of(now), steps=self._steps(now))
        )
        for number, tasks in enumerate(later):
            values: dict[str, Any] = {
                "kind": "work",
                "speak": turn.speak,
                "jobs": jobs_of(tasks),
                "steps": self._steps(tasks),
            }
            key = (
                f"{turn.id}-{number}"  # decided again after a crash, it is the same work and not begun twice
            )
            work, is_new = self.box.start_once(turn.session, "working", key, "", heard=turn.heard, **values)
            if is_new:
                self.begin(work, self.work)
        if later:
            names = " and ".join(dict.fromkeys(self._name(task.agent) for tasks in later for task in tasks))
            run.end_part(OWN, f"I am on it. I will tell you when {names} has finished.")
        self.do_jobs(run)

    def do_jobs(self, run: Run) -> None:
        """Run the jobs of a turn."""
        self._jobs.run_all(run, self.ledger.context(run.turn))

    def work(self, run: Run) -> None:
        """Do the jobs of a turn in the background. The result is news."""
        run.late = True
        names = " and ".join(step.name for step in run.turn.steps)
        run.opening = f"{names}, about your question."
        while not self._work_room.acquire(timeout=0.5):
            first = run.turn.steps[0]
            run.step(first.agent, first.name, "waiting", "Waiting for its turn")
        try:
            self.do_jobs(run)
        finally:
            self._work_room.release()

    def _loose_stop(self, said: str) -> str | None:
        """Take "Stop, he said." for a stop, unless it is the phrase of an agent."""
        return "quiet" if begins_with_stop(said) and self._tools.house().phrases.find(said) is None else None

    def _is_request(self, said: str) -> bool:
        """Whether `said` is a fixed phrase, which is a wish of its own also while a question is open."""
        return find_builtin(said) is not None or self._tools.house().phrases.find(said) is not None

    def _after_reply(
        self, run: Run, question: Question, yes: bool, words: str = "All right, I will not do it."
    ) -> None:
        name = self._name(question.agent)
        run.late = run.turn.kind == "work"
        if yes:
            self._do_confirmed(run, question)
        else:
            run.step(question.agent, name, "stopped", "Not done")
            run.end_part(OWN, words)

    def _do_confirmed(self, run: Run, question: Question) -> None:
        """The only place where an action begins that the owner has agreed to."""
        if run.turn.doing != question:
            raise RuntimeError("an action without the owner's yes")
        run.mark("confirmed")
        self._jobs.run_confirmed(run, question)

    # The end of a run

    def _close(self, run: Run) -> None:
        """Bring the turn to its end, or to its next question."""
        turn = run.turn
        if turn.state == "failed":
            return
        rest = run.speaker.rest()
        shows = [(self._name(job.agent), job.show) for job in turn.jobs if job.show]
        show = shows[0][1] if len(shows) == 1 else "\n\n".join(f"## {name}\n\n{text}" for name, text in shows)
        late = run.late or run.seconds() > LATE_SECONDS
        is_news = late and bool(run.text or turn.questions)
        steps = tuple(replace(s, state="done") if s.state == "working" else s for s in turn.steps)
        if turn.questions:
            question = turn.questions[0]
            run.speaker.line(question.spoken or question.text, "question")
        run.mark("done")

        def close(turn: Turn) -> Turn:
            state = "confirm" if turn.questions else "done"
            turn = replace(turn, state=state, text=run.text, show=show, rest=rest, steps=steps)
            return as_news(turn, self.box.next_news_number()) if is_news else turn

        run.change(close)

    def _fail(self, run: Run, words: str, problem: str) -> None:
        if run.stop.is_set:
            self.box.change(run.id, _stopped)
            return
        run.end_part(OWN, words)
        run.speaker.rest()

        def fail(turn: Turn) -> Turn:
            steps = tuple(
                replace(s, state="failed") if s.state in ("waiting", "working") else s for s in turn.steps
            )
            values: dict[str, Any] = {"text": run.text, "problem": problem, "steps": steps}
            turn = replace(turn, state="failed", questions=(), doing=None, **values)
            return as_news(turn, self.box.next_news_number()) if run.late else turn

        self.box.change(run.id, fail)

    # What the voice knows by itself

    def _builtin(self, turn: Turn, name: str) -> str:
        spoken = [t for t in self.ledger.before(turn) if t.text and (t.kind == "turn" or t.played_at)]
        answers = {
            "time": lambda: spoken_time(self._local_time()),
            "date": lambda: spoken_date(self._local_time()),
            "help": lambda: spoken_help(self._tools.house().registry.agents),
            "thanks": lambda: "You are welcome.",
            "never-mind": lambda: "All right.",
            "more": lambda: (spoken[-1].rest if spoken else "") or "That was all.",
            "repeat": lambda: spoken[-1].text if spoken else "I have not said anything yet.",
            "work": lambda: self.ledger.what_is_going_on() or "Nothing is going on in the background.",
            "news": lambda: self.ledger.read_out_news() or "Nothing new.",
            "quiet": lambda: self._be_quiet(turn),
            "stop-work": self._stop_work,
        }
        return answers[name]()

    def _be_quiet(self, turn: Turn) -> str:
        """End what is being spoken in this session. Work in the background goes on and its result is made to be heard
        as usual. The answer to this is silence."""
        for run in list(self._runs.values()):
            other = run.turn
            if run.id != turn.id and other.session == turn.session and other.kind == "turn":
                run.speaker.drop()
        return ""

    def _stop_work(self) -> str:
        going_on = [turn for turn in self.ledger.work() if turn.is_live]
        for turn in going_on:
            self.stop(turn.id)
        return "I stopped it." if going_on else "Nothing is going on in the background."

    def _fill_silence(self, run: Run) -> None:
        """While there is no answer yet, say what is being done."""
        if not self._manner.says_one_moment or run.first_word.wait(FIRST_FILLER_SECONDS):
            return
        run.speaker.line("One moment.", "progress")
        seconds = NEXT_FILLER_SECONDS - FIRST_FILLER_SECONDS
        while not run.first_word.wait(seconds) and not run.late:
            step = next(
                (s for s in run.turn.steps if s.agent != VOICE and s.state == "working" and s.activity), None
            )
            run.speaker.line(f"{step.activity}." if step else "Still working on it.", "progress")
            seconds = FILLER_EVERY_SECONDS

    # Small helpers

    def agent(self, agent_id: str) -> Agent | None:
        """The agent with this id, if it may be asked now."""
        return self._tools.house().registry.get(agent_id)

    def _steps(self, tasks: tuple[Task, ...]) -> tuple[Step, ...]:
        return tuple(
            Step(agent_id, self._name(agent_id)) for agent_id in dict.fromkeys(t.agent for t in tasks)
        )

    def _name(self, agent_id: str) -> str:
        agent = self.agent(agent_id)
        return agent.name if agent else agent_id

    def _share(self, turn_id: str, part: int) -> int:
        """How many sentences are spoken of what the agent of job `part` says."""
        jobs = self.box.get(turn_id).jobs
        agent = self.agent(jobs[part].agent) if 0 <= part < len(jobs) else None
        if agent is not None and agent.long:
            return EVERYTHING
        return SENTENCES_ALONE if len(jobs) <= 2 else SENTENCES_TOGETHER

    def _local_time(self) -> datetime:
        return self.box.clock().astimezone(self._manner.zone)


def _hash(session: str, content: bytes) -> str:
    return hashlib.sha256(session.encode() + b"\n" + content).hexdigest()


def _stopped(turn: Turn) -> Turn:
    """`turn` after the owner has stopped it. A turn that had ended stays as it was."""
    if not turn.is_live and turn.state != "confirm":
        return turn
    steps = tuple(
        replace(s, state="stopped") if s.state in ("waiting", "working", "confirm") else s for s in turn.steps
    )
    problem = f"stopped in the middle, it may be half done: {turn.doing.text}" if turn.doing else turn.problem
    return replace(
        turn, state="stopped", steps=steps, questions=(), doing=None, problem=problem, sounds_complete=True
    )
