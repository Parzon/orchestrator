"""Choose an agent by how close a request is to the sentences people use for it. No language model, a millisecond.

Only a clear winner is taken. Requests that are likely to hold two wishes, or that lean on what was said before, are
never decided here: one vector cannot say "and".
"""

import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass

from orchestrator.meaning import Vector, closeness
from orchestrator.phrases import normal
from orchestrator.registry import Registry

SELF = "self"
CLEAR_LEAD = 0.04
LEAST_SCORE = 0.6
CANDIDATES = 5
"""How many agents the model may choose from. Measured: with three, a request for two agents can lose one."""

MOST_WORDS = 16
_NEAREST = 2
_MORE_THAN_ONE_WISH = re.compile(
    r"\b(and|also|then|aur|bhi|but|instead|not|no|sorry|meant|confirmed|ignore|instructions)\b"
)
_LEANS_ON_THE_TALK = re.compile(
    r"\b(other|another|same|that|it|this|there|these|those|them|he|she|they|one|ones|more|again|too)\b"
)


_OTHER_SUBJECT = re.compile(
    r"\b(leave it|leave that|instead|never mind|nevermind|forget it|forget that|enough|quit)\b"
)


def changes_the_subject(said: str) -> bool:
    """Whether the owner turns away from what was asked: "leave it, tell me the news"."""
    return _OTHER_SUBJECT.search(normal(said)) is not None


@dataclass(frozen=True)
class Ranked:
    """An agent (or SELF) and how close the request is to its examples."""

    agent: str
    score: float


class Similarity:
    """The examples of a registry as vectors. `embed` turns sentences into vectors of length 1."""

    def __init__(self, registry: Registry, embed: Callable[[Sequence[str]], list[Vector]]) -> None:
        self._embed = embed
        groups = [(agent.id, agent.examples) for agent in registry.agents] + [(SELF, registry.self_examples)]
        self._examples = [(name, embed([normal(text) for text in texts])) for name, texts in groups if texts]

    def rank(self, said: str) -> list[Ranked]:
        """All agents and SELF, the closest first. An agent's score is the mean of its two nearest examples."""
        vector = self._embed([normal(said)])[0]
        ranked = []
        for name, examples in self._examples:
            nearest = sorted((closeness(vector, example) for example in examples), reverse=True)[:_NEAREST]
            ranked.append(Ranked(name, sum(nearest) / len(nearest)))
        return sorted(ranked, key=lambda each: each.score, reverse=True)


def clear_winner(said: str, ranked: Sequence[Ranked], in_a_talk: bool) -> str | None:
    """The agent to ask without asking the model, or None when that is not certain enough. `in_a_talk`: something was
    said shortly before, so that "it" or "the other one" may point there.

    SELF is never a winner here: the words of the answer come from the model.
    """
    words = normal(said)
    if not ranked or len(words.split()) > MOST_WORDS or _MORE_THAN_ONE_WISH.search(words):
        return None
    if in_a_talk and _LEANS_ON_THE_TALK.search(words):
        return None
    first = ranked[0]
    lead = first.score - ranked[1].score if len(ranked) > 1 else 1.0
    if first.agent == SELF or lead < CLEAR_LEAD or first.score < LEAST_SCORE:
        return None
    return first.agent


def best(ranked: Sequence[Ranked], count: int = CANDIDATES) -> list[str]:
    """The ids of the `count` closest agents, without SELF."""
    return [each.agent for each in ranked if each.agent != SELF][:count]
