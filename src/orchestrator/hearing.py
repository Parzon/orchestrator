"""Short words: what the owner is likely to say at this moment, and what they meant when it was heard badly.

A word of a third of a second is easily written wrong ("Now" for "no"). The speech service compares the sound with the
phrases that mean something now and says which one fits. It is wrong for about one other word in seventeen, so it only
counts when what was written makes no sense by itself, and it never turns something close to a no into anything else.
"""

from collections.abc import Callable
from dataclasses import dataclass

from orchestrator.phrases import normal
from orchestrator.questions import is_nearly_no, is_no, is_yes

MOST_WORDS = 3

STOPS = ("stop", "quiet", "be quiet", "enough", "never mind", "leave it")
ALWAYS = (
    *STOPS,
    "more",
    "tell me more",
    "go on",
    "continue",
    "say that again",
    "repeat that",
    "thank you",
    "how far is it",
    "stop the job",
    "what time is it",
    "news",
    "good morning",
)
YES_AND_NO = (
    "yes",
    "yeah",
    "yep",
    "yes please",
    "do it",
    "go ahead",
    "sure",
    "okay",
    "no",
    "nope",
    "no thanks",
    "don't",
    "don't do it",
    "cancel",
    "not now",
)


@dataclass(frozen=True)
class Heard:
    """What speech recognition wrote, and which of the likely phrases the sound was, if any."""

    text: str
    expected: str | None = None


def likely_phrases(is_asked: bool, is_awaited: bool) -> tuple[str, ...]:
    """What means something now. They compete with each other, so all of them are named.

    `is_asked`: a question waits for yes or no. `is_awaited`: an agent waits for an answer in the owner's own words,
    which must not be bent into a phrase; only the ways to stop are named then.
    """
    if is_asked:
        return (*ALWAYS, *YES_AND_NO)
    return STOPS if is_awaited else ALWAYS


def understood(heard: Heard, is_asked: bool, is_phrase: Callable[[str], bool]) -> str:
    """The words to go on with: the expected phrase when what was written is one to three words that mean nothing by
    themselves, else what was written."""
    words = heard.text
    if heard.expected is None or not 1 <= len(normal(words).split()) <= MOST_WORDS or is_phrase(words):
        return words
    if is_asked and (is_yes(words) or is_no(words)):
        return words
    if is_asked and is_nearly_no(words) and not is_no(heard.expected):
        return words
    return f"{heard.expected.capitalize()}."
