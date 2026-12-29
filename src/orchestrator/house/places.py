"""Where the house agents look, and how: files, one address and two programs. Each place can be set by a variable."""

import json
import os
import subprocess
import urllib.request
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from orchestrator.house.speaking import CannotAnswerError

SECONDS = 15


def _place(variable: str, default: str) -> Path:
    return Path(os.environ.get(variable, default)).expanduser()


def projects_folder() -> Path:
    """The folder of project files, with projects.json, ideas/ and YOUR-TODO.md."""
    return _place("ORCHESTRATOR_PROJECTS", "/opt/killer-projects")


def briefings_folder() -> Path:
    """One folder a day with meta.json."""
    return _place("ORCHESTRATOR_BRIEFINGS", "~/apps/briefing/outbox")


def facts_file() -> Path:
    """What the owner asked to remember. The voice reads the same file."""
    return _place("ORCHESTRATOR_FACTS", "~/.local/share/orchestrator/facts.md")


def server_state() -> dict[str, Any]:
    """What the cockpit knows about this machine now. Raises CannotAnswerError."""
    url = os.environ.get("ORCHESTRATOR_STATE", "http://127.0.0.1:9940/api/state")
    try:
        with urllib.request.urlopen(url, timeout=SECONDS) as answer:  # noqa: S310  an address of this machine
            return dict(json.load(answer))
    except (OSError, ValueError) as error:
        raise CannotAnswerError("I cannot reach the cockpit, which knows how the machine is.") from error


def run_program(command: Sequence[str]) -> str:
    """The output of a program of this server. Raises CannotAnswerError when it is missing, slow or fails."""
    folder = Path.home() / ".local/bin"
    program = os.environ.get(f"ORCHESTRATOR_{command[0].upper()}", str(folder / command[0]))
    try:
        done = subprocess.run(
            [program, *command[1:]], capture_output=True, text=True, timeout=SECONDS, check=False
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        raise CannotAnswerError(f"I cannot run {command[0]}.") from error
    if done.returncode:
        raise CannotAnswerError(f"I got no answer from {command[0]}.")
    return done.stdout


def read_json(path: Path) -> Any:
    """Raises CannotAnswerError when the file is absent or damaged."""
    try:
        return json.loads(path.read_bytes())
    except (OSError, ValueError) as error:
        raise CannotAnswerError(f"I cannot read {path.name}.") from error
