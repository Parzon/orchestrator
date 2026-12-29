"""Put the parts together: from the settings to a server that is ready to listen."""

import logging
import os
import threading
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from orchestrator import __version__
from orchestrator.agents import run_agent
from orchestrator.builtin import FIXED_SENTENCES
from orchestrator.conductor import Conductor
from orchestrator.guard import allowed_hosts
from orchestrator.meaning import Meaning, MeaningError
from orchestrator.model import Model
from orchestrator.phrases import PhraseBook
from orchestrator.recovery import resume
from orchestrator.registry import Registry, RegistryError, read_registry
from orchestrator.server import VoiceDoor
from orchestrator.settings import Settings
from orchestrator.similarity import Similarity
from orchestrator.speaker import MORE
from orchestrator.tools import House, Manner, Tools
from orchestrator.turns import TurnBox
from orchestrator.voice import Voice, VoiceError
from orchestrator.web import Site

log = logging.getLogger(__name__)


class HouseFile:
    """agents.toml, read again when it has changed. A file that cannot be read leaves the agents as they were."""

    def __init__(self, path: Path, meaning: Meaning | None) -> None:
        self._path = path
        self._meaning = meaning
        self._lock = threading.Lock()
        self._stamp: tuple[int, int] | None = None
        self._house = House(Registry(()), PhraseBook(()))

    def __call__(self) -> House:
        """The house as the file describes it now."""
        with self._lock:
            try:
                found = self._path.stat()
                stamp = (found.st_mtime_ns, found.st_size)
                if stamp != self._stamp:
                    self._stamp = stamp
                    self._read()
            except (OSError, RegistryError, UnicodeDecodeError) as error:
                log.error("%s cannot be read, the agents stay as they were: %s", self._path, error)
            return self._house

    def _read(self) -> None:
        registry = read_registry(self._path.read_text(encoding="utf-8"), Path.home())
        phrases = PhraseBook(registry.agents)
        for problem in (*registry.problems, *phrases.problems):
            log.warning("%s: %s", self._path.name, problem)
        similarity = Similarity(registry, self._meaning) if self._meaning else None
        self._house = House(registry, phrases, similarity)
        log.info("agents: %s", ", ".join(agent.id for agent in registry.agents) or "none")


def load_meaning(folder: Path) -> Meaning | None:
    """The small model on the CPU, or None (with a line in the log) when it cannot be used."""
    try:
        return Meaning(folder)
    except MeaningError as error:
        log.warning("choosing without similarity: %s", error)
        return None


def agent_environment(settings: Settings) -> dict[str, str]:
    """What an agent finds in its environment: that of this service, and where the voice keeps its facts."""
    return {**os.environ, "ORCHESTRATOR_FACTS": str(settings.facts)}


def make_service(settings: Settings) -> VoiceDoor:
    """Everything, ready for `serve_forever`. What was cut off by the last stop goes on from here."""
    house = HouseFile(settings.agents, load_meaning(settings.meaning))
    voice = Voice(settings.speech_url, settings.voice)
    model = Model(settings.model_url)
    environment = agent_environment(settings)

    def facts() -> str:
        try:
            return settings.facts.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            return ""

    tools = Tools(
        house=house,
        stream=model.stream,
        transcribe=voice.transcribe,
        speak=voice.speak,
        run_agent=lambda agent, order, watch, stop: run_agent(agent, order, watch, stop, environment),
        facts=facts,
    )
    manner = Manner(
        settings.recordings,
        ZoneInfo(settings.time_zone),
        settings.model_patience_seconds,
        settings.says_one_moment,
    )
    conductor = Conductor(TurnBox(settings.turns), tools, manner)

    def health() -> dict[str, Any]:
        registry = house().registry
        return {
            "ok": True,
            "program": "orchestrator",
            "remembers_keys": True,
            "version": __version__,
            "agents": len(registry.agents),
            "registry_problems": list(registry.problems) + list(house().phrases.problems),
            "speech": voice.is_up(),
            "model": model.is_up(),
            "similarity": house().similarity is not None,
        }

    hosts = allowed_hosts(settings.port, settings.extra_hosts)
    site = Site(conductor, lambda: house().registry, voice.speak, health, settings.web, hosts)
    door = VoiceDoor(site, settings.port)
    threading.Thread(target=_warm_up, args=(house, voice), name="warm-up", daemon=True).start()
    log.info("taken up again after a restart: %d", resume(conductor))
    return door


def _warm_up(house: HouseFile, voice: Voice) -> None:
    """Read the registry, and make the sentences that are said often, so that they are there at once."""
    house()
    for sentence in (*FIXED_SENTENCES, MORE):
        try:
            voice.speak(sentence)
        except VoiceError as error:
            log.warning("no sound at the start: %s", error)
            return
