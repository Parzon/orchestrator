"""HTTP without sockets: which request gets which answer. `server` puts it on the network. See docs/http.md."""

import json
import logging
import re
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, urlsplit

from orchestrator.conductor import BusyError, Conductor, RequestError
from orchestrator.consent import NotOpenError
from orchestrator.guard import check_request
from orchestrator.pages import page
from orchestrator.questions import Speech
from orchestrator.registry import Registry
from orchestrator.turns import UnknownTurnError
from orchestrator.views import agent_view, job_view, news_view, turn_view
from orchestrator.voice import Spoken, VoiceError

JSON_TYPE = "application/json; charset=utf-8"
SESSION = re.compile(r"[A-Za-z0-9_-]{1,64}")
MOST_WAIT_SECONDS = 20.0
_TURN = re.compile(r"/api/(?:turns|jobs)/([0-9a-f-]{1,40})(?:/(confirm|stop|played)|/sounds/([0-9]{1,5}))?")
_NEWS = re.compile(r"/api/news/([0-9]{1,16})/(played|claim)")

STATUS_OF_ERROR: dict[type[Exception], int] = {
    UnknownTurnError: 404,
    NotOpenError: 409,
    RequestError: 400,
    BusyError: 429,
}

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Answer:
    """An HTTP answer. The headers of `server.SECURITY_HEADERS` are added when it is sent."""

    status: int
    content_type: str
    body: bytes
    headers: tuple[tuple[str, str], ...] = ()


@dataclass(frozen=True)
class Request:
    """One request. `read_body` gives the whole body, or raises OSError when the client stopped sending."""

    method: str
    target: str
    headers: Mapping[str, str]
    read_body: Callable[[int], bytes]


class _RefusedError(Exception):
    def __init__(self, status: int, reason: str) -> None:
        super().__init__(reason)
        self.status = status


@dataclass(frozen=True)
class Site:
    """Everything the web part needs. `health` returns JSON-ready values."""

    conductor: Conductor
    registry: Callable[[], Registry]
    speak: Callable[[str], Spoken]
    health: Callable[[], dict[str, Any]]
    web: Path
    hosts: frozenset[str]

    def answer(self, request: Request) -> Answer:
        """Answer one request. Never raises: whatever goes wrong becomes {"error": "one sentence"}."""
        try:
            return self._route(request)
        except _RefusedError as error:
            return as_json({"error": str(error)}, error.status)
        except tuple(STATUS_OF_ERROR) as error:
            return as_json({"error": str(error)}, STATUS_OF_ERROR[type(error)])
        except Exception:
            log.exception("unexpected error while answering a request")
            return as_json({"error": "internal error, see the log of the service"}, 500)

    def _route(self, request: Request) -> Answer:
        split = urlsplit(request.target)
        path = split.path
        refusal = check_request(request.method, request.headers, self.hosts, takes_sound=path == "/api/hear")
        if refusal is not None:
            raise _RefusedError(refusal.status, refusal.error)
        query = dict(parse_qsl(split.query, keep_blank_values=True))
        posts = request.method == "POST"
        turn_path = _TURN.fullmatch(path)
        if path in ("/api/say", "/api/hear") or _NEWS.fullmatch(path) or (turn_path and turn_path[2]):
            if not posts:
                raise _RefusedError(405, "this address takes a POST")
            return self._post(path, query, request)
        if posts:
            raise _RefusedError(405 if path.startswith("/api/") else 404, "nothing is taken at this address")
        return self._get(path, query)

    def _get(self, path: str, query: dict[str, str]) -> Answer:
        found = _TURN.fullmatch(path)
        if found and found[3] is not None:
            return self._sound(found[1], int(found[3]))
        if found:
            turn = self.conductor.box.wait(found[1], _number(query, "after"), _seconds_to_wait(query))
            return as_json(turn_view(turn))
        lists: dict[str, Callable[[], dict[str, Any]]] = {
            "/health": self.health,
            "/api/agents": lambda: {"agents": [agent_view(agent) for agent in self.registry().agents]},
            "/api/news": lambda: self._news(_number(query, "after"), _seconds_to_wait(query)),
            "/api/jobs": lambda: {"jobs": [job_view(turn) for turn in self.conductor.ledger.work()]},
        }
        if path in lists:
            return as_json(lists[path]())
        found_page = None if path.startswith("/api/") else page(self.web, path)
        if found_page is None:
            raise _RefusedError(404, "there is nothing at this address")
        return Answer(200, found_page.content_type, found_page.body, (("Cache-Control", found_page.cache),))

    def _news(self, after: int, seconds: float) -> dict[str, Any]:
        end = time.monotonic() + seconds
        while not (found := self.conductor.ledger.news(after)) and time.monotonic() < end:
            self.conductor.box.wait_for_change(end - time.monotonic())
        items = [news_view(turn) for turn in found]
        return {"items": items, "last": items[-1]["n"] if items else after}

    def _sound(self, turn_id: str, number: int) -> Answer:
        """A sound is made again when it is not in memory any more, for example after a restart."""
        sounds = self.conductor.box.get(turn_id).sounds
        if number >= len(sounds):
            raise _RefusedError(404, "there is no sound with this number")
        try:
            wav = self.speak(sounds[number].text).wav
        except VoiceError as error:
            raise _RefusedError(503, str(error)) from error
        return Answer(200, "audio/wav", wav, (("Cache-Control", "private, max-age=3600"),))

    def _post(self, path: str, query: dict[str, str], request: Request) -> Answer:
        try:
            raw = request.read_body(int(request.headers["content-length"]))
        except OSError as error:
            raise _RefusedError(408, "the body did not arrive") from error
        if path == "/api/hear":
            return self._hear(raw, query, request.headers["content-type"])
        body = _object(raw)
        if path == "/api/say":
            turn = self.conductor.say(_text(body, "text"), _session(body), _flag(body, "speak", False))
            return as_json(turn_view(turn), 201)
        news = _NEWS.fullmatch(path)
        if news:
            return self._change_news(int(news[1]), news[2], body)
        found = _TURN.fullmatch(path)
        assert found  # the caller has checked it
        return self._change_turn(found[1], found[2], body)

    def _change_news(self, number: int, what: str, body: dict[str, Any]) -> Answer:
        turn_id = self.conductor.ledger.turn_of_news(number).id
        if what == "played":
            return self._played(turn_id, body)
        if not self.conductor.ledger.claim(turn_id, _device(body)):
            raise _RefusedError(409, "another device reads this out, or it was heard already")
        return as_json({"claimed": True, "turn": turn_id})

    def _change_turn(self, turn_id: str, what: str, body: dict[str, Any]) -> Answer:
        if what == "confirm":
            turn = self.conductor.confirm(turn_id, _text(body, "id"), _flag(body, "yes", None))
            return as_json(turn_view(turn))
        if what == "stop":
            return as_json(turn_view(self.conductor.stop(turn_id)))
        return self._played(turn_id, body)

    def _hear(self, sound: bytes, query: dict[str, str], content_type: str) -> Answer:
        speak = query.get("speak", "0") in ("1", "true")
        speech = None
        if "started_ms_ago" in query and "device" in query:
            began = self.conductor.box.clock() - timedelta(
                milliseconds=min(_number(query, "started_ms_ago"), 600_000)
            )
            speech = Speech(began, _device(query))
        return as_json(
            turn_view(self.conductor.hear(sound, content_type, _session(query), speak, speech)), 201
        )

    def _played(self, turn_id: str, body: dict[str, Any]) -> Answer:
        event = _text(body, "event")
        number = body.get("n")
        if event not in ("started", "ended") or (number is not None and type(number) is not int):
            raise _RefusedError(400, 'the body must look like {"n": 0, "event": "started" or "ended"}')
        self.conductor.ledger.played(turn_id, number, event, _device(body))
        return as_json({"ok": True})


def as_json(value: Any, status: int = 200) -> Answer:
    """JSON with ASCII characters only: text from outside can hold half of a pair, which UTF-8 cannot carry."""
    return Answer(status, JSON_TYPE, json.dumps(value).encode("ascii"), (("Cache-Control", "no-store"),))


def _object(raw: bytes) -> dict[str, Any]:
    try:
        value = json.loads(raw or b"{}")
    except (ValueError, RecursionError) as error:
        raise _RefusedError(400, "the body is not JSON") from error
    if not isinstance(value, dict):
        raise _RefusedError(400, "the body must be a JSON object")
    return value


def _text(body: dict[str, Any], key: str) -> str:
    value = body.get(key)
    if not isinstance(value, str):
        raise _RefusedError(400, f"{key} must be a text")
    try:
        value.encode("utf-8")
    except UnicodeEncodeError as error:
        raise _RefusedError(400, f"{key} is not real text") from error
    return value


def _flag(body: dict[str, Any], key: str, default: bool | None) -> bool:
    value = body.get(key, default)
    if not isinstance(value, bool):
        raise _RefusedError(400, f"{key} must be true or false")
    return value


def _session(values: Mapping[str, Any]) -> str:
    session = values.get("session", "default")
    if not isinstance(session, str) or not SESSION.fullmatch(session):
        raise _RefusedError(400, "session must be 1 to 64 letters, digits, - or _")
    return session


def _device(values: Mapping[str, Any]) -> str:
    device = values.get("device", "")
    if not isinstance(device, str) or (device and not SESSION.fullmatch(device)):
        raise _RefusedError(400, "device must be 1 to 64 letters, digits, - or _")
    return device


def _seconds_to_wait(query: Mapping[str, str]) -> float:
    """A GET with `after` waits until there is something newer; `wait` shortens that, and 0 answers at once."""
    if "after" not in query:
        return 0.0
    return min(float(_number(query, "wait")) if "wait" in query else MOST_WAIT_SECONDS, MOST_WAIT_SECONDS)


def _number(query: Mapping[str, str], key: str) -> int:
    value = query.get(key, "0")
    if not (value.isascii() and value.isdigit() and len(value) <= 15):
        raise _RefusedError(400, f"{key} must be a whole number")
    return int(value)
