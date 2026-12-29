"""What the voice answers by itself, without a model and without an agent: the time, stop, more, how far is it."""

import re
from collections.abc import Sequence
from datetime import datetime

from orchestrator.phrases import Phrase, compile_phrase, core, fits, normal
from orchestrator.registry import Agent

_PATTERNS = {
    "quiet": ["(stop|quiet|be quiet|silence|enough|shut up|stop (it|that|this|now|talking)|bas|chup|ruko)"],
    "stop-work": [
        "(stop|cancel) (the|that|this|your|all) (work|job|jobs|task)",
        "(stop|cancel) (working on it|everything you are doing)",
    ],
    "work": [
        "(what are you|are you still) (doing|working on|working) [on it|on that|at the moment]",
        "how far (is it|are you|is that) [with it|with that]",
        "(is it|is that|are you) (ready|done|finished) [yet]",
    ],
    "more": [
        "[tell me|read|say] [the] (more|rest) [of it]",
        "(go on|continue|keep going|and then|read it all)",
    ],
    "repeat": [
        "(repeat|say) [that|it] again",
        "repeat [that|it]",
        "(what did you say|pardon|come again|sorry what|once more please|say again)",
    ],
    "never-mind": ["(never mind|nevermind|leave it|leave that|forget it|nothing|rehne do)"],
    "time": ["[tell me] (what time is it|whats the time|what is the time|the time|time kya hua)"],
    "date": [
        "(what day is it|whats the date|what is the date|what is todays date|whats todays date) [today]"
    ],
    "news": ["(anything new|any results|what did i miss|is anything ready|any updates) [for me]"],
    "help": [
        "what can (you|i) (do|ask|ask you) [for me]",
        "(who can i ask|which agents (are there|do you have))",
    ],
    "thanks": [
        "(thanks|thank you|thank you so much|thanks a lot|shukriya|dhanyavaad) [that is all|thats all]"
    ],
}
_PHRASES: list[tuple[str, Phrase]] = [
    (name, compile_phrase(pattern)) for name, patterns in _PATTERNS.items() for pattern in patterns
]

FIXED_SENTENCES = (
    "One moment.",
    "The model is busy. I will answer as soon as it is free.",
    "Still working on it.",
    "This needs a tap on the screen.",
    "All right, I will not do it.",
    "Sorry, yes or no?",
    "I did not understand, so I take it as a no.",
    "I did not hear anything.",
    "You are welcome.",
    "All right.",
)
"""Said often: their sounds are made when the service starts."""


def find_builtin(said: str) -> str | None:
    """The name of the built-in answer that `said` asks for, or None."""
    if not core(said):
        return None
    return next((name for name, phrase in _PHRASES if fits(phrase, said)), None)


MOST_WORDS_OF_A_STOP = 3
_STOP_SOMETHING = frozenset({"the", "my", "all", "your", "a", "and"})
"""After "stop" these begin an order about a thing ("stop the music") or a term ("stop and wait")."""


def begins_with_stop(said: str) -> bool:
    """Whether `said` is a stop with one or two words behind it that belong to somebody else: "Stop, he said."."""
    words = normal(said).split()
    return (
        words[:1] == ["stop"] and len(words) <= MOST_WORDS_OF_A_STOP and not _STOP_SOMETHING & set(words[1:2])
    )


_TURNS_AWAY = re.compile(
    r"\b(leave it|leave that|instead|never mind|nevermind|forget it|forget that|enough|quit)\b"
)


def ends_waiting(said: str) -> bool:
    """Whether the owner turns away from an agent that expects an answer: "stop", or "leave it, tell me the news"."""
    name = find_builtin(said)
    if name is None and begins_with_stop(said):
        return True
    return name in ("quiet", "never-mind") or _TURNS_AWAY.search(normal(said)) is not None


def spoken_time(moment: datetime) -> str:
    """`moment` in its own time zone: "It is 11:05 in the morning."."""
    part = "at night"
    for hour, name in (
        (5, "in the morning"),
        (12, "in the afternoon"),
        (17, "in the evening"),
        (21, "at night"),
    ):
        if moment.hour >= hour:
            part = name
    return f"It is {moment.hour % 12 or 12}:{moment:%M} {part}."


def spoken_date(moment: datetime) -> str:
    """The day in words: "Today is Tuesday, 29 December."."""
    return f"Today is {moment:%A}, {moment.day} {moment:%B}."


def spoken_help(agents: Sequence[Agent]) -> str:
    """The names of the agents and one thing to say."""
    names = [agent.name for agent in agents]
    if not names:
        return "Nobody is there to ask yet. I can tell you the time."
    listed = names[0] if len(names) == 1 else f"{', '.join(names[:-1])} and {names[-1]}"
    example = next((agent.examples[0] for agent in agents if agent.examples), "")
    return f"You can ask me about: {listed}." + (f" For example: {example}." if example else "")
