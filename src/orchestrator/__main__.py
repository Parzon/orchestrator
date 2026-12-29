"""The command line.

python3 -m orchestrator serve --config settings.toml     answer on 127.0.0.1
python3 -m orchestrator check --config settings.toml     read the settings and the registry, and say what is wrong
python3 -m orchestrator ask "is the server okay"         ask the running service, as the app does
"""

import argparse
import logging
import sys
from pathlib import Path

from orchestrator.client import Client, ClientError
from orchestrator.phrases import PhraseBook
from orchestrator.registry import RegistryError, read_registry
from orchestrator.service import make_service
from orchestrator.settings import Settings, SettingsError, read_settings


def _settings(path: Path) -> Settings:
    try:
        return read_settings(path.read_text(encoding="utf-8"), path.resolve().parent, Path.home())
    except (OSError, SettingsError) as error:
        sys.exit(f"{path}: {error}")


def _check(settings: Settings) -> int:
    try:
        registry = read_registry(settings.agents.read_text(encoding="utf-8"), Path.home())
    except (OSError, RegistryError) as error:
        print(f"{settings.agents}: {error}")
        return 1
    problems = [*registry.problems, *PhraseBook(registry.agents).problems]
    if not (settings.web / "index.html").is_file():
        problems.append(f"the app is missing: there is no {settings.web / 'index.html'}")
    for problem in problems:
        print(problem)
    print(f"{len(registry.agents)} agents: {', '.join(agent.id for agent in registry.agents)}")
    return 1 if problems else 0


def main(arguments: list[str] | None = None) -> int:
    """Returns the exit code."""
    parser = argparse.ArgumentParser(
        prog="orchestrator", description=__doc__, formatter_class=argparse.RawTextHelpFormatter
    )
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("serve", "check"):
        commands.add_parser(name).add_argument("--config", type=Path, default=Path("settings.toml"))
    ask = commands.add_parser("ask")
    ask.add_argument("text")
    ask.add_argument("--session", default="terminal")
    ask.add_argument("--port", type=int, default=9960)
    given = parser.parse_args(arguments)
    if given.command == "ask":
        try:
            return Client(given.port, given.session).talk(given.text, print)
        except ClientError as error:
            sys.exit(str(error))
    settings = _settings(given.config)
    if given.command == "check":
        return _check(settings)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    with make_service(settings) as door:
        logging.info("listening on http://%s:%s", *door.server_address[:2])
        try:
            door.serve_forever()
        except KeyboardInterrupt:
            return 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
