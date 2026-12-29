"""Ask the running service from a terminal, the way the app does it."""

import json
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any


class ClientError(Exception):
    """The service does not answer, or refuses."""


@dataclass(frozen=True)
class Client:
    """The service on this machine at `port`."""

    port: int
    session: str

    def call(self, path: str, body: bytes | None = None, content_type: str = "application/json") -> Any:
        """GET `path`, or POST `body` to it; the JSON of the answer."""
        home = f"http://127.0.0.1:{self.port}"
        headers = {"Origin": home, "X-Orchestrator": "1", "Content-Type": content_type}
        request = urllib.request.Request(home + path, body, headers)  # noqa: S310  always this machine
        try:
            with urllib.request.urlopen(request, timeout=60) as answer:  # noqa: S310
                return json.load(answer)
        except urllib.error.HTTPError as error:
            raise ClientError(json.load(error).get("error", str(error))) from error
        except OSError as error:
            raise ClientError(f"the orchestrator does not answer on port {self.port}") from error

    def say(self, text: str, speak: bool = False) -> Any:
        """Begin a turn."""
        body = {"text": text, "session": self.session, "speak": speak}
        return self.call("/api/say", json.dumps(body).encode())

    def follow(self, turn: Any, see: Callable[[Any], None]) -> Any:
        """Wait until the turn has ended or asks something; `see` gets every state on the way."""
        while turn["state"] in ("hearing", "thinking", "working") or not turn["sounds_complete"]:
            turn = self.call(f"/api/turns/{turn['id']}?after={turn['version']}&wait=20")
            see(turn)
        return turn

    def talk(self, text: str, show: Callable[[str], None]) -> int:
        """Ask, show what happens and the answer. Returns 0 when there was one, else 1."""
        seen: set[str] = set()

        def see(turn: Any) -> None:
            for step in turn["steps"]:
                line = f"  [{step['name']}] {step['activity'] or step['state']}"
                if step["state"] == "working" and line not in seen:
                    seen.add(line)
                    show(line)

        turn = self.follow(self.say(text), see)
        if turn["text"]:
            show(turn["text"])
        if turn["confirm"]:
            show(f"{turn['confirm']['text']} (answer in the app)")
        return 1 if turn["state"] == "failed" else 0
