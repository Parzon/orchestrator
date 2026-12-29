"""Read agents.toml: which programs may be asked, what for, and by which fixed phrases.

Only agents in this file can ever be started. The model names one by its id; the command comes from here.
"""

import re
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Any

AGENT_ID = re.compile(r"[a-z][a-z0-9]*(-[a-z0-9]+)*")
RESERVED_IDS = frozenset({"voice", "self"})
"""Names the voice uses for itself."""

DEFAULT_TIMEOUT_SECONDS = 60
SLOW_TIMEOUT_SECONDS = 1800
MOST_EXAMPLES = 60
KNOWN_KEYS = frozenset(
    {
        "id",
        "name",
        "command",
        "good_for",
        "examples",
        "phrases",
        "slow",
        "long",
        "enabled",
        "timeout_seconds",
    }
)


class RegistryError(ValueError):
    """The file cannot be read as TOML at all. str() says why."""


@dataclass(frozen=True)
class Agent:
    """One program that can be asked. `good_for` and `examples` are what the choice is made from.

    `long`: its answers are spoken to the end; of all others only the first two sentences.
    """

    id: str
    name: str
    command: tuple[str, ...]
    good_for: str
    examples: tuple[str, ...] = ()
    phrases: tuple[str, ...] = ()
    slow: bool = False
    long: bool = False
    timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS


@dataclass(frozen=True)
class Registry:
    """The enabled agents in the order of the file, and what was wrong with entries that were left out."""

    agents: tuple[Agent, ...]
    problems: tuple[str, ...] = ()
    self_examples: tuple[str, ...] = ()
    """What the voice answers by itself, or not at all."""

    def get(self, agent_id: str) -> Agent | None:
        """The enabled agent with this id, or None."""
        return next((agent for agent in self.agents if agent.id == agent_id), None)


def read_registry(content: str, home: Path) -> Registry:
    """The registry in `content`. An entry with a mistake is left out and named in `problems`: one bad entry must not
    silence the others. "~/" at the start of a part of the command is `home`. Raises RegistryError for text that is
    not TOML or has no list of agents.
    """
    try:
        data = tomllib.loads(content)
    except tomllib.TOMLDecodeError as error:
        raise RegistryError(f"not valid TOML: {error}") from error
    entries = data.get("agent", [])
    if not isinstance(entries, list):
        raise RegistryError("agents are written as [[agent]], with two brackets")
    agents: list[Agent] = []
    problems: list[str] = []
    for number, entry in enumerate(entries, start=1):
        label = (
            f"agent {number} ({entry.get('id', 'no id')})" if isinstance(entry, dict) else f"agent {number}"
        )
        try:
            agent = _read_agent(entry, home)
        except ValueError as error:
            problems.append(f"{label}: {error}")
            continue
        if any(other.id == agent.id for other in agents):
            problems.append(f"{label}: the id is used twice")
        elif entry.get("enabled", True):
            agents.append(agent)
    own = data.get("self", {})
    try:
        self_examples = _texts(own if isinstance(own, dict) else {}, "examples")
    except ValueError as error:
        self_examples = ()
        problems.append(f"self: {error}")
    return Registry(tuple(agents), tuple(problems), self_examples)


def _read_agent(entry: Any, home: Path) -> Agent:
    if not isinstance(entry, dict):
        raise ValueError("not a table")
    unknown = sorted(set(entry) - KNOWN_KEYS)
    if unknown:
        raise ValueError(f"unknown setting {', '.join(unknown)}")
    agent_id = _text(entry, "id")
    if not AGENT_ID.fullmatch(agent_id) or agent_id in RESERVED_IDS:
        raise ValueError("the id must be lower-case words joined by hyphens, and not a reserved name")
    slow = _flag(entry, "slow", False)
    _flag(entry, "enabled", True)
    timeout = entry.get("timeout_seconds", SLOW_TIMEOUT_SECONDS if slow else DEFAULT_TIMEOUT_SECONDS)
    if isinstance(timeout, bool) or not isinstance(timeout, int | float) or timeout <= 0:
        raise ValueError("timeout_seconds must be a number above 0")
    command = _texts(entry, "command")
    if not command:
        raise ValueError("command must name a program")
    return Agent(
        id=agent_id,
        name=_text(entry, "name"),
        command=tuple(str(home / part[2:]) if part.startswith("~/") else part for part in command),
        good_for=_text(entry, "good_for"),
        examples=_texts(entry, "examples")[:MOST_EXAMPLES],
        phrases=_texts(entry, "phrases"),
        slow=slow,
        long=_flag(entry, "long", False),
        timeout_seconds=float(timeout),
    )


def _text(entry: dict[str, Any], key: str) -> str:
    value = entry.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{key} must be a text that is not empty")
    return " ".join(value.split())


def _texts(entry: dict[str, Any], key: str) -> tuple[str, ...]:
    value = entry.get(key, [])
    if not isinstance(value, list) or any(not isinstance(item, str) or not item.strip() for item in value):
        raise ValueError(f"{key} must be a list of texts")
    return tuple(value)


def _flag(entry: dict[str, Any], key: str, default: bool) -> bool:
    value = entry.get(key, default)
    if not isinstance(value, bool):
        raise ValueError(f"{key} must be true or false")
    return value
