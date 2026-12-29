"""The outside world as the conductor sees it: functions it is given, and how it should behave."""

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from zoneinfo import ZoneInfo

from orchestrator.choosing import Stream
from orchestrator.hearing import Heard
from orchestrator.jobs import RunAgent
from orchestrator.phrases import PhraseBook
from orchestrator.registry import Registry
from orchestrator.similarity import Similarity
from orchestrator.voice import Spoken


@dataclass(frozen=True)
class House:
    """The registry as it is now, with its phrases and examples made ready. Without the small model on the CPU there is
    no `similarity`, and the language model chooses from all agents."""

    registry: Registry
    phrases: PhraseBook
    similarity: Similarity | None = None


@dataclass(frozen=True)
class Tools:
    """The outside world, as functions. Tests put their own in."""

    house: Callable[[], House]
    stream: Stream
    transcribe: Callable[[bytes, str, Sequence[str]], Heard]
    speak: Callable[[str], Spoken]
    run_agent: RunAgent
    facts: Callable[[], str]


@dataclass(frozen=True)
class Manner:
    """How the voice behaves: its place in the world and its patience."""

    recordings: Path
    zone: ZoneInfo
    patience_seconds: float = 2.0
    says_one_moment: bool = True
