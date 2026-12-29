"""Read settings.toml. Every setting has a default, and a mistake is reported in words."""

import tomllib
from dataclasses import dataclass, fields
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


class SettingsError(ValueError):
    """The file has a mistake. str() says which setting and what is expected."""


@dataclass(frozen=True)
class Settings:
    """All settings. Paths are absolute."""

    port: int = 9960
    extra_hosts: tuple[str, ...] = ()
    time_zone: str = "Asia/Kolkata"
    model_url: str = "http://127.0.0.1:9931"
    model_name: str = "glimmer"
    speech_url: str = "http://127.0.0.1:9961"
    voice: str = ""
    model_patience_seconds: float = 2.0
    says_one_moment: bool = True
    agents: Path = Path("agents.toml")
    web: Path = Path("web")
    data: Path = Path("data")
    meaning: Path = Path("~/local-ai/models-cpu/embeddings/bge-small-en-v1.5")

    @property
    def turns(self) -> Path:
        """The folder of turns."""
        return self.data / "turns"

    @property
    def facts(self) -> Path:
        """The file of remembered facts, which the owner may edit."""
        return self.data / "facts.md"

    @property
    def recordings(self) -> Path:
        """Where a recording is until it was transcribed."""
        return self.data / "recordings"


_LEAST = {"port": 1, "model_patience_seconds": 0.1}


def read_settings(content: str, folder: Path, home: Path) -> Settings:
    """The settings in `content`, the text of a file in `folder`. Raises SettingsError for the first mistake.

    A path that begins with "~/" is below `home`; any other relative path is below `folder`.
    """
    try:
        data = tomllib.loads(content)
    except tomllib.TOMLDecodeError as error:
        raise SettingsError(f"not valid TOML: {error}") from error
    defaults = Settings()
    known = {field.name for field in fields(Settings)}
    unknown = sorted(set(data) - known)
    if unknown:
        raise SettingsError(f"unknown setting: {', '.join(unknown)}")
    values = {name: _checked(name, data.get(name, getattr(defaults, name)), defaults) for name in known}
    for name in ("agents", "web", "data", "meaning"):
        text = str(values[name])
        path = home / text[2:] if text.startswith("~/") else Path(text)
        values[name] = path if path.is_absolute() else folder / path
    try:
        ZoneInfo(values["time_zone"])
    except (ZoneInfoNotFoundError, ValueError) as error:
        raise SettingsError(f"time_zone is not known: {values['time_zone']}") from error
    return Settings(**values)


def _checked(name: str, value: Any, defaults: Settings) -> Any:
    default = getattr(defaults, name)
    if name == "extra_hosts":
        if not isinstance(value, list | tuple) or any(not isinstance(host, str) for host in value):
            raise SettingsError("extra_hosts must be a list of names")
        return tuple(value)
    if isinstance(default, Path):
        if not isinstance(value, str | Path):
            raise SettingsError(f"{name} must be a path")
        return value
    if isinstance(default, bool):
        if not isinstance(value, bool):
            raise SettingsError(f"{name} must be true or false")
        return value
    if isinstance(default, float | int):
        whole = isinstance(default, int)
        if isinstance(value, bool) or not isinstance(value, int if whole else int | float):
            raise SettingsError(f"{name} must be a {'whole ' if whole else ''}number")
        if value < _LEAST[name]:
            raise SettingsError(f"{name} must be at least {_LEAST[name]}")
        return value
    if not isinstance(value, str):
        raise SettingsError(f"{name} must be a text")
    return value.rstrip("/") if name.endswith("_url") else value
