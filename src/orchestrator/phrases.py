"""Fixed phrases: requests that are recognised by their words, without a model.

A pattern is written the way people speak: lower-case words, `(a|b c)` for one of several, `[a|b c]` for one of several
or nothing, and `*` for any words. "how is the night shift [doing] [today]". Capitals, punctuation and
little words at the edges ("hey", "please", "um") do not matter, neither here nor in what was said.

A pattern with a backslash or "(?" is a regular expression instead, for an agent that makes its patterns by program: it
must fit the whole of what was said, as it was written, without regard to capitals.
"""

import re
from collections.abc import Iterable
from dataclasses import dataclass

from orchestrator.registry import Agent

EDGE_WORDS = frozenset(
    "hey hello hi um uh uhm hmm er okay ok so well please kindly just now yaar na ji bhai then alright".split()  # noqa: SIM905  reads better
)
"""Dropped at the start and end of what was said, never when nothing else is left."""

MOST_RAW_CHARACTERS = 200
"""Longer sentences are not tried with regular expressions, which can take very long on them."""

_NOT_A_WORD = re.compile(r"[^\w\s]+")
_PIECE = re.compile(r"\s+|\(|\)|\[|\]|\||\*|[^\s()\[\]|*]+")


class PatternError(ValueError):
    """The pattern cannot be read. str() says why."""


@dataclass(frozen=True)
class Phrase:
    """A pattern made ready. Each `*` is a group of the expression, so that what it swallowed can be counted."""

    pattern: str
    expression: re.Pattern[str]
    is_raw: bool = False


def normal(text: str) -> str:
    """The words of `text` in lower case, one space between them, without punctuation: "What's up?" is "whats up"."""
    without_apostrophes = text.lower().replace("'", "").replace("’", "")
    return " ".join(_NOT_A_WORD.sub(" ", without_apostrophes).split())


def core(text: str) -> str:
    """`normal(text)` without EDGE_WORDS at the start and the end, unless nothing would be left."""
    words = normal(text).split()
    start, end = 0, len(words)
    while start < end and words[start] in EDGE_WORDS:
        start += 1
    while end > start and words[end - 1] in EDGE_WORDS:
        end -= 1
    return " ".join(words[start:end] or words)


def compile_phrase(pattern: str) -> Phrase:
    """Raises PatternError for brackets that do not match, or a pattern without a single fixed word."""
    if "\\" in pattern or "(?" in pattern:
        return _compile_raw(pattern)
    parts: list[str] = []
    open_brackets: list[str] = []
    for piece in _PIECE.findall(pattern):
        if piece.isspace():
            continue
        if piece in "([":
            open_brackets.append(piece)
            parts.append("(?:")
        elif piece in ")]":
            if not open_brackets or open_brackets.pop() != {")": "(", "]": "["}[piece]:
                raise PatternError(f"the brackets do not match in: {pattern}")
            parts.append(")?" if piece == "]" else ")")
        elif piece == "|":
            if not open_brackets:
                raise PatternError(f"| belongs inside brackets in: {pattern}")
            parts.append("|")
        elif piece == "*":
            parts.append(r"((?:\S+ )+?)")
        else:
            words = normal(piece).split()
            parts.extend(re.escape(word) + " " for word in words)
    if open_brackets:
        raise PatternError(f"the brackets do not match in: {pattern}")
    if not re.search(r"[a-z0-9]", normal(pattern)):
        raise PatternError(f"no fixed word in: {pattern}")
    return Phrase(pattern, re.compile("".join(parts)))


def _compile_raw(pattern: str) -> Phrase:
    try:
        return Phrase(pattern, re.compile(pattern, re.IGNORECASE), is_raw=True)
    except re.error as error:
        raise PatternError(f"{error} in the regular expression: {pattern[:80]}") from error


def fits(phrase: Phrase, said: str) -> bool:
    """Whether all of `said` is this phrase. Tried with and without the little words at the edges."""
    return exactness(phrase, said) > 0


def exactness(phrase: Phrase, said: str) -> int:
    """How many words of `said` the phrase names itself, 0 when it does not fit. Of two that fit, the more exact one is
    meant. Words that `*` took do not count; in brackets or not makes no difference, nor does a regular expression."""
    words = len(core(said).split())
    if phrase.is_raw:
        does_fit = len(said) <= MOST_RAW_CHARACTERS and phrase.expression.fullmatch(said.strip())
        return words if does_fit else 0
    for text in (core(said), normal(said)):
        found = phrase.expression.fullmatch(text + " ")
        if found:
            swallowed = sum(len(group.split()) for group in found.groups() if group)
            return len(text.split()) - swallowed
    return 0


@dataclass(frozen=True)
class Found:
    """The agent whose phrase was said. `is_open`: the phrase takes any words, so it may have swallowed too much."""

    agent: str
    is_open: bool


class PhraseBook:
    """The phrases and the examples of all agents. A phrase that cannot be read is left out and named in `problems`."""

    def __init__(self, agents: Iterable[Agent]) -> None:
        self._phrases: list[tuple[Phrase, str]] = []
        self._examples: dict[str, str] = {}
        self._names: list[tuple[re.Pattern[str], str]] = []
        problems: list[str] = []
        for agent in agents:
            name = re.escape(agent.name.lower().removeprefix("the "))
            called = rf"(?:hey |ok |okay )?(?:(?:ask|tell) (?:the )?{name}[ ,:]+(?:to |about )?|(?:the )?{name}[,:.] ?)(?=\S)"
            self._names.append((re.compile(called, re.IGNORECASE), agent.id))
            for example in agent.examples:
                self._examples.setdefault(core(example), agent.id)
            for pattern in agent.phrases:
                try:
                    self._phrases.append((compile_phrase(pattern), agent.id))
                except PatternError as error:
                    problems.append(f"agent {agent.id}: {error}")
        self.problems = tuple(problems)

    def find(self, said: str) -> Found | None:
        """The agent whose example `said` is, word for word, or whose phrase; or None. Of two that fit equally well, the one that stands first
        in the registry: the owner decides by the order of the file."""
        example_of = self._examples.get(core(said))
        if example_of is not None:
            return Found(example_of, is_open=False)
        found = [(phrase, agent_id) for phrase, agent_id in self._phrases if fits(phrase, said)]
        if not found:
            return None
        phrase, agent_id = max(found, key=lambda pair: exactness(pair[0], said))
        return Found(agent_id, is_open="*" in phrase.pattern and not phrase.is_raw)

    def called(self, said: str) -> tuple[str, str] | None:
        """The agent that is called by its name, and what it is asked: "Server, how hot is it", "ask the tutor for a
        hint". A sentence that only begins with the name ("Server sends an answer") calls nobody.
        """
        for pattern, agent_id in self._names:
            found = pattern.match(said.strip())
            if found:
                return agent_id, said.strip()[found.end() :]
        return None

    def begins_with(self, said: str, but_not: str) -> str | None:
        """The agent, other than `but_not`, whose fixed phrase of two words or more `said` begins with."""
        words = normal(said).split()
        for size in range(len(words), 1, -1):
            beginning = " ".join(words[:size])
            for phrase, agent_id in self._phrases:
                if (
                    agent_id != but_not
                    and not phrase.is_raw
                    and "*" not in phrase.pattern
                    and fits(phrase, beginning)
                ):
                    return agent_id
        return None
