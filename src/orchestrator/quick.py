"""Decide without the language model, when that is certain: a fixed phrase, a clear winner by similarity, or a sentence
with "and" whose parts are each one of these. Everything else is left to the model.
"""

import re
from collections.abc import Sequence
from dataclasses import dataclass

from orchestrator.decision import Task
from orchestrator.phrases import PhraseBook
from orchestrator.similarity import Ranked, Similarity, clear_winner

MOST_PARTS = 4
LEAST_WORDS_AFTER_A_NAME = 3
"""While an agent waits for an answer: "Server, client" may be one."""

_JOINT = r"(?:and also|and then|and|also|aur)"
_HAS_A_JOINT = re.compile(rf"\s{_JOINT}\s", re.IGNORECASE)
_SPLIT = re.compile(rf"\s*[,.;]\s*{_JOINT}\s+|\s+{_JOINT}\s+|\s*[,;]\s+", re.IGNORECASE)
_SECOND_WISH = re.compile(
    r"\b(?:and|then|also|aur)\b.*\b(?:tell|whats?|hows?|which|who|when|where|is|are|switch|turn|stop|read|give|show|"
    r"remember|note|find|ask)\b",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class Quick:
    """The tasks that are certain, or none; `how` they were found; and how close all agents are, for the model."""

    tasks: tuple[Task, ...]
    how: str
    ranked: tuple[Ranked, ...]


def decide_quickly(
    said: str, phrases: PhraseBook, similarity: Similarity | None, in_a_talk: bool, waiting: str | None = None
) -> Quick:
    """What can be decided at once. `waiting` is an agent that expects the owner's next words: they go to it, unless
    another agent is called by its name or by a fixed phrase."""
    ranked = tuple(similarity.rank(said)) if similarity else ()
    called = phrases.called(said)
    if called is not None and (waiting is None or len(called[1].split()) >= LEAST_WORDS_AFTER_A_NAME):
        return Quick((Task(*called),), "name", ranked)
    phrase = phrases.find(said)
    if phrase is not None and not (phrase.is_open and _SECOND_WISH.search(said)):
        return Quick((Task(phrase.agent, said),), "phrase", ranked)
    if waiting is not None:
        other = phrases.begins_with(said, but_not=waiting)
        task = Task(other, said) if other else Task(waiting, said, answering=True)
        return Quick((task,), "beginning" if other else "its own question", ranked)
    winner = clear_winner(said, ranked, in_a_talk)
    if winner is not None:
        return Quick((Task(winner, said),), "similarity", ranked)
    return Quick(_by_parts(said, phrases, similarity), "parts", ranked)


def _by_parts(said: str, phrases: PhraseBook, similarity: Similarity | None) -> tuple[Task, ...]:
    """One task for each agent when every part of `said` is certain by itself, else nothing.

    Every part but the first may lean on the one before ("and how is that going"), so words like "it" are not allowed.
    """
    if not _HAS_A_JOINT.search(said):
        return ()
    parts = [part for part in _SPLIT.split(said.strip(" .?!")) if part.strip()]
    if not 2 <= len(parts) <= MOST_PARTS:
        return ()
    asked: dict[str, list[str]] = {}
    for part in parts:
        phrase = phrases.find(part)
        ranked: Sequence[Ranked] = similarity.rank(part) if similarity else ()
        agent = phrase.agent if phrase else clear_winner(part, ranked, in_a_talk=True)
        if agent is None:
            return ()
        asked.setdefault(agent, []).append(part)
    return tuple(Task(agent, " and ".join(requests)) for agent, requests in asked.items())
