"""Questions about the turns that were kept: what is new, what is going on, what was said before."""

from dataclasses import replace
from datetime import timedelta

from orchestrator.builtin import ends_waiting
from orchestrator.decision import Exchange
from orchestrator.turns import Turn, TurnBox, UnknownTurnError, iso_time, read_time

MOST_HISTORY = 5
HISTORY_HOURS = 2
MOST_ENDED_WORK = 20
CLAIM_SECONDS = 20
SHOWN_MINUTES = 10
"""How long a result without sound is offered after a device has first seen it."""


class Ledger:
    """Reads the TurnBox, and notes in it what was played."""

    def __init__(self, box: TurnBox) -> None:
        self._box = box

    def news(self, after: int = 0) -> list[Turn]:
        """Results that nobody has heard yet, with a number above `after`, oldest first."""
        new = [t for t in self._box.recent() if t.news is not None and t.news > after and t.played_at is None]
        return sorted((t for t in new if not self._was_only_shown(t)), key=lambda turn: turn.news or 0)

    def offer(self, turns: list[Turn]) -> None:
        """Note that these results were given to a device."""
        now = self._box.now()
        for turn in turns:
            if turn.offered_at is None:
                self._box.change(turn.id, lambda t: replace(t, offered_at=t.offered_at or now))

    def _was_only_shown(self, turn: Turn) -> bool:
        """Whether this result has no sound, so that no device can ever say it was played, and was offered a while ago.
        Without this it would stay open for ever."""
        if turn.offered_at is None or turn.sounds or not turn.sounds_complete:
            return False
        return self._box.clock() - read_time(turn.offered_at) > timedelta(minutes=SHOWN_MINUTES)

    def work(self) -> list[Turn]:
        """Work in the background: what goes on or waits for the owner, and the last ones that ended."""
        work = [turn for turn in self._box.recent() if turn.kind == "work"]
        ended = {t.id for t in [t for t in work if not t.is_live and t.state != "confirm"][-MOST_ENDED_WORK:]}
        return [turn for turn in work if turn.id in ended or turn.is_live or turn.state == "confirm"]

    def before(self, turn: Turn) -> list[Turn]:
        """The earlier turns of the same session, oldest first."""
        return [
            t for t in self._box.recent() if t.session == turn.session and t.id != turn.id and t.at <= turn.at
        ]

    def history(self, turn: Turn) -> list[Exchange]:
        """The last exchanges of this session, for the model and the agents."""
        oldest = self._box.clock() - timedelta(hours=HISTORY_HOURS)
        found = [
            Exchange(t.heard, _what_was_heard(t))
            for t in self.before(turn)
            if t.heard and read_time(t.at) >= oldest and (t.kind == "turn" or t.played_at)
        ]
        return found[-MOST_HISTORY:]

    def waiting_agent(self, turn: Turn) -> str | None:
        """The agent that expects the owner's next words in this session, or None.

        The newest reply that expected something counts, until its time is over, the same agent has replied without
        expecting anything, or the owner has turned away from it. Other things may be asked in between.
        """
        replied = set()
        for earlier in reversed(self.before(turn)):
            if ends_waiting(earlier.heard):
                return None
            for job in (job for job in reversed(earlier.jobs) if job.state == "done"):
                if job.expects_seconds and job.agent not in replied:
                    waited = read_time(turn.at) - read_time(earlier.changed_at)
                    return job.agent if waited <= timedelta(seconds=job.expects_seconds) else None
                replied.add(job.agent)
        return None

    def context(self, turn: Turn) -> str:
        """`history` as text for an agent."""
        return "\n".join(f"Owner: {e.said}\nVoice: {e.reply[:400]}" for e in self.history(turn)[-3:])

    def turn_of_news(self, number: int) -> Turn:
        """The turn whose result has this number. Raises UnknownTurnError."""
        for turn in self._box.recent():
            if turn.news == number:
                return turn
        raise UnknownTurnError("there is no news with this number")

    def claim(self, turn_id: str, device: str) -> bool:
        """`device` is about to read this result out. False when another one has said so less than CLAIM_SECONDS ago,
        or when the result was heard already."""
        now = self._box.clock()

        def note(turn: Turn) -> Turn:
            free = turn.claimed_at is None or now - read_time(turn.claimed_at) > timedelta(
                seconds=CLAIM_SECONDS
            )
            if turn.played_at is None and (free or turn.claimed_by == device):
                return replace(turn, claimed_by=device, claimed_at=iso_time(now))
            return turn

        turn = self._box.change(turn_id, note)
        return turn.played_at is None and turn.claimed_by == device

    def played(self, turn_id: str, sound: int | None, event: str, device: str) -> None:
        """A device says that it has "started" or "ended" a sound; without a number, the whole result."""
        now = self._box.now()

        def note(turn: Turn) -> Turn:
            kind = next((s.kind for s in turn.sounds if s.n == sound), "answer")
            if event == "started" and kind != "progress":
                last = max(sound or 0, turn.played_to or 0)
                turn = replace(turn, played_at=turn.played_at or now, played_to=last)
            if event == "ended" and turn.questions and sound is not None and turn.questions[0].sound == sound:
                question = replace(turn.questions[0], heard_at=now, heard_on=device)
                turn = replace(turn, questions=(question, *turn.questions[1:]))
            return turn

        self._box.change(turn_id, note)

    def read_out_news(self) -> str:
        """All results that nobody has heard, as one text. They count as heard now."""
        unheard = self.news()
        for turn in unheard:
            self._box.change(turn.id, lambda turn: replace(turn, played_at=self._box.now()))
        return "\n".join(turn.text for turn in unheard)

    def what_is_going_on(self) -> str:
        """The work in the background in a sentence for each, "" when there is none."""
        parts = []
        for turn in (turn for turn in self.work() if turn.is_live):
            step = next((s for s in turn.steps if s.state in ("working", "waiting")), turn.steps[0])
            minutes = int((self._box.clock() - read_time(turn.at)).total_seconds() // 60)
            since = (
                "since a moment ago" if minutes < 1 else f"for {minutes} minute{'s' if minutes > 1 else ''}"
            )
            parts.append(f"{step.name} has been working {since}. {step.activity}".strip().rstrip(".") + ".")
        return " ".join(parts)


def _what_was_heard(turn: Turn) -> str:
    """The answer and the question of `turn`. When its sounds were cut short, only what was begun."""
    whole = " ".join([turn.text, *(question.text for question in turn.questions[:1])]).strip()
    spoken = [sound for sound in turn.sounds if sound.kind != "progress"]
    if turn.played_to is None or not spoken or turn.played_to >= spoken[-1].n:
        return whole
    return " ".join(sound.text for sound in spoken if sound.n <= turn.played_to) + " (interrupted here)"
