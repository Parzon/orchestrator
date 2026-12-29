"""What the model says by itself, sentence by sentence, without claims that something was done.

When no agent was asked, nothing was done. Language models say "I have set the alarm" all the same, so a sentence that
claims or promises an action is replaced by a fixed one, and what follows it is dropped.
"""

import re
from collections.abc import Callable

from orchestrator.sentences import SentenceCutter

INSTEAD = "I cannot do that yet."

_DID = (
    r"(?:set|sent|saved|switched|turned|locked|unlocked|opened|closed|booked|ordered|called|added|deleted|removed|moved|"
    r"started|stopped|scheduled|cancelled|canceled|noted|remembered|written|posted|published|paid|transferred|played|"
    r"reminded|messaged|emailed|informed|updated|changed|restarted|confirmed)"
)
_WILL = (
    r"(?:set|send|save|switch|turn|lock|unlock|open|close|book|order|call|add|delete|remove|move|start|stop|schedule|"
    r"cancel|note|remember|write|post|publish|pay|transfer|play|remind|message|email|inform|let (?:him|her|them)|"
    r"update|change|restart|take care)"
)
_CLAIM = re.compile(
    rf"^(?:\W*(?:ok(?:ay)?|sure|yes|right|alright)\W+)*(?:done|all set|noted|got it, i)\b"
    rf"|\bi(?:'ve| have|'ll have| just)? (?:now |just |already )?{_DID}\b"
    rf"|\bi(?:'ll| will|'m going to| am going to) (?:now |just )?{_WILL}\b"
    rf"|\b(?:has|have) been {_DID}\b"
    rf"|\b(?:is|are) (?:now )?(?:on|off|{_DID})(?: now| for you)?[.!]*$"
    r"|\b(?:is|are) now (?:on|off)\b",
    re.IGNORECASE,
)


_DENIAL = re.compile(r"\b(?:whether|if|not|never|cannot|\w+n't)\b", re.IGNORECASE)


def claims_an_action(sentence: str) -> bool:
    """Whether `sentence` says that the voice did or will do something."""
    words = sentence.replace("’", "'").strip()
    return _CLAIM.search(words) is not None and _DENIAL.search(words) is None


class OwnWords:
    """Takes the model's words as they are written and hands on whole sentences that may be said."""

    def __init__(self, say: Callable[[str], None]) -> None:
        self._say = say
        self._cutter = SentenceCutter()
        self._ended = False
        self.text = ""

    def feed(self, piece: str) -> None:
        """The next piece of the model's words."""
        for sentence in self._cutter.feed(piece):
            self._add(sentence)

    def finish(self) -> str:
        """The model has finished. Returns all that was said."""
        for sentence in self._cutter.rest():
            self._add(sentence)
        return self.text

    def _add(self, sentence: str) -> None:
        if self._ended:
            return
        if claims_an_action(sentence):
            sentence, self._ended = INSTEAD, True
        piece = f" {sentence}" if self.text else sentence
        self.text += piece
        self._say(piece)
