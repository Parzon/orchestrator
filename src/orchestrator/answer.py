"""Make one answer out of what several agents say at the same time.

One agent has the floor: what it says is added at once. The others are kept until it has finished; then the next one
that has something to say gets the floor. So the text only ever grows at its end, and nobody is cut into.
"""

from dataclasses import dataclass


@dataclass
class _Speaker:
    pieces: str = ""
    added: int = 0
    finished: bool = False


class Answer:
    """The text of a turn while it is being made. Used by one thread at a time."""

    def __init__(self) -> None:
        self.text = ""
        self._speakers: dict[int, _Speaker] = {}
        self._floor: int | None = None

    def piece(self, job: int, text: str) -> list[tuple[int, str]]:
        """The agent of `job` says `text` next. Returns what is new at the end of the whole answer, with its job."""
        self._speaker(job).pieces += text
        return self._add_what_can_be_said()

    def finish(self, job: int, reply: str = "") -> list[tuple[int, str]]:
        """The agent of `job` is done; `reply` is its whole answer. Returns what is new, as `piece` does.

        When the reply begins with what was said already, only the rest is added. When it is something else, what was
        said stays said: the pieces are the answer then.
        """
        speaker = self._speaker(job)
        whole, said = reply.strip(), speaker.pieces.strip()
        if whole.startswith(said):
            lead = speaker.pieces[: len(speaker.pieces) - len(speaker.pieces.lstrip())]
            speaker.pieces = lead + whole
        speaker.finished = True
        return self._add_what_can_be_said()

    def _speaker(self, job: int) -> _Speaker:
        return self._speakers.setdefault(job, _Speaker())

    def _add_what_can_be_said(self) -> list[tuple[int, str]]:
        new: list[tuple[int, str]] = []
        while True:
            if self._floor is None:
                self._floor = self._next()
                if self._floor is None:
                    return new
                if self.text and not self.text.endswith("\n"):
                    self.text += "\n"
            speaker = self._speakers[self._floor]
            piece = speaker.pieces[speaker.added :] if speaker.added else speaker.pieces.lstrip()
            speaker.added = len(speaker.pieces)
            if piece:
                self.text += piece
                new.append((self._floor, piece))
            if not speaker.finished:
                return new
            self._floor = None

    def _next(self) -> int | None:
        """Who speaks next: somebody who is finished before somebody who has only begun."""
        waiting = [(not s.finished, job) for job, s in self._speakers.items() if s.added < len(s.pieces)]
        return min(waiting)[1] if waiting else None
