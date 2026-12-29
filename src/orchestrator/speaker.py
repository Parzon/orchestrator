"""Turn a growing answer into sounds, one sentence after the other, while the rest is still being written.

A long answer is not read to its end: after two sentences the rest is kept, and the owner can ask for "more". The whole
text is always on the screen.
"""

import logging
import queue
import re
import threading
from collections.abc import Callable

from orchestrator.sentences import SentenceCutter, speakable
from orchestrator.voice import Spoken, VoiceError

MORE = "Say more for the rest."
MOST_CHARACTERS = 320
"""A second sentence is only spoken when both together are not longer than this."""

EVERYTHING = 1_000_000
_SENTENCE_END = re.compile(r"[.!?।…][\"')\]]*$")

log = logging.getLogger(__name__)


class Speaker:
    """The sounds of one turn. `say` and `line` return at once; a thread of its own makes the sounds in order.

    speak(text)                makes a sound; raises VoiceError. None: this turn is only read, and nothing is spoken
    add(seconds, text, kind)   is called for every finished sound, in order
    fail(why)                  is called for a sentence that could not be made; the others follow all the same
    share(part)                how many sentences of this agent's answer are spoken
    """

    def __init__(
        self,
        speak: Callable[[str], Spoken] | None,
        add: Callable[[float, str, str], None],
        fail: Callable[[str], None],
        share: Callable[[int], int],
    ) -> None:
        self._speak = speak
        self._add = add
        self._fail = fail
        self._share = share
        self._cutter = SentenceCutter()
        self._part: int | None = None
        self._used = 0
        self._characters = 0
        self._rest: list[str] = []
        self._dropped = False
        self._waiting: queue.Queue[tuple[str, str] | None] = queue.Queue()
        self._thread = threading.Thread(target=self._work, name="speaker", daemon=True)
        self._thread.start()

    def say(self, part: int, piece: str) -> None:
        """The answer goes on with `piece`, which belongs to the agent number `part`."""
        if self._speak is None:
            return
        if part != self._part:
            self._flush()
            self._part, self._used, self._characters = part, 0, 0
        for sentence in self._cutter.feed(piece):
            self._sentence(sentence)

    def line(self, text: str, kind: str) -> None:
        """Say `text` next, whole."""
        self._flush()
        self._waiting.put((text, kind))

    def rest(self) -> str:
        """End the last sentence, and return what was not spoken."""
        self._flush()
        if self._rest:
            self._waiting.put((MORE, "progress"))
        return " ".join(self._rest)

    def finish(self) -> None:
        """End the last sentence, and wait until every sound was made."""
        self._flush()
        self._waiting.put(None)
        self._thread.join()

    def drop(self) -> None:
        """Make no more sounds."""
        self._dropped = True

    def _flush(self) -> None:
        for sentence in self._cutter.rest():
            self._sentence(sentence)

    def _sentence(self, sentence: str) -> None:
        words = speakable(sentence)
        if not words:
            return
        share = self._share(self._part if self._part is not None else 0)
        too_long = share < EVERYTHING and self._characters + len(words) > MOST_CHARACTERS
        if self._used and (self._used >= share or too_long):
            self._rest.append(sentence)
            self._used = max(self._used, share)  # what follows from this agent is not spoken either
            return
        self._characters += len(words)
        self._used += bool(_SENTENCE_END.search(words))
        self._waiting.put((words, "answer"))

    def _work(self) -> None:
        while (item := self._waiting.get()) is not None:
            text, kind = item
            if self._dropped or self._speak is None:
                continue
            try:
                spoken = self._speak(text)
            except VoiceError as error:
                log.warning("no sound: %s", error)
                self._fail(str(error))
                continue
            if not self._dropped:
                self._add(spoken.seconds, text, kind)
