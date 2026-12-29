"""A second door in the form of OpenAI's chat API, so that programs that know only that can talk to the voice:
Home Assistant, Open WebUI and others.

`GET /v1/models` and `POST /v1/chat/completions`, whole or as a stream. Only the last message of the user is taken; the
talk so far is known here already. Nothing that needs a tap can be confirmed through this door.
"""

import hashlib
import json
import time
from collections.abc import Iterator, Mapping
from typing import Any

from orchestrator.conductor import Conductor, RequestError
from orchestrator.guard import METHODS, MOST_JSON_BYTES, Refusal, check_body
from orchestrator.turns import Turn

NAME = "voice"
PATHS = ("/v1/models", "/v1/chat/completions")
MOST_BYTES = 8 * MOST_JSON_BYTES
"""These clients send the whole talk every time."""

ANSWER_SECONDS = 25.0
"""Home Assistant's app gives up after 30. What takes longer becomes news in the app."""

LATER = "I am still working on it. The app will tell you when it is done."


def check(method: str, headers: Mapping[str, str], hosts: frozenset[str]) -> Refusal | None:
    """As `guard.check_request` for programs that send neither an Origin nor our own header.

    A web page of somebody else is still kept out: a browser sends JSON to another site only after asking first, which
    is refused here, and it always names its Origin.
    """
    host = headers.get("host", "").lower()
    if host not in hosts:
        return Refusal(403, "this host name is not allowed")
    if "origin" in headers and headers["origin"].lower() not in (f"http://{host}", f"https://{host}"):
        return Refusal(403, "the Origin is not this service")
    if method not in METHODS:
        return Refusal(405, "this method is not allowed")
    return check_body(headers, takes_sound=False, most_bytes=MOST_BYTES) if method == "POST" else None


def models() -> dict[str, Any]:
    """The one model there is."""
    return {
        "object": "list",
        "data": [{"id": NAME, "object": "model", "created": 0, "owned_by": "orchestrator"}],
    }


def begin(conductor: Conductor, body: dict[str, Any]) -> Turn:
    """Begin a turn with the last message of the user. Raises RequestError when there is none.

    One talk of the client is one session here: it is known by its first message.
    """
    messages = body.get("messages")
    said = [_text(m.get("content")) for m in messages if isinstance(m, dict) and m.get("role") == "user"] if isinstance(messages, list) else []  # fmt: skip
    if not said:
        raise RequestError("there is no message of the user")
    session = f"door-{hashlib.sha256(said[0].encode('utf-8', errors='replace')).hexdigest()[:16]}"
    return conductor.say(said[-1], session, speak=False)[0]


def _text(content: Any) -> str:
    """The words of a message: a text, or a list of parts of which the texts count."""
    if isinstance(content, str):
        return content
    parts = content if isinstance(content, list) else []
    return " ".join(
        str(part.get("text", "")) for part in parts if isinstance(part, dict) and part.get("type") == "text"
    )


def words(conductor: Conductor, turn: Turn, seconds: float = ANSWER_SECONDS) -> Iterator[str]:
    """The answer, piece by piece as it grows. A question that needs a tap is only named."""
    end = time.monotonic() + seconds
    given = 0
    while True:
        if turn.text[given:]:
            yield turn.text[given:]
            given = len(turn.text)
        if not turn.is_live:
            break
        if time.monotonic() >= end:
            yield ("\n" if given else "") + LATER
            return
        turn = conductor.box.wait(turn.id, turn.version, end - time.monotonic())
    if turn.state == "confirm" and turn.questions:
        question = turn.questions[0]
        yield ("\n" if given else "") + (
            f"Please confirm in the app: {question.text}" if question.tap else question.text
        )


def whole(turn: Turn, text: str) -> dict[str, Any]:
    """The answer in one piece."""
    choice = {"index": 0, "message": {"role": "assistant", "content": text}, "finish_reason": "stop"}
    usage = {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}
    return {**_frame(turn, "chat.completion"), "choices": [choice], "usage": usage}


def stream(turn: Turn, pieces: Iterator[str]) -> Iterator[bytes]:
    """The answer as server-sent events."""
    first: dict[str, str] = {"role": "assistant"}
    for piece in pieces:
        yield _event(turn, {**first, "content": piece}, None)
        first = {}
    yield _event(turn, first, "stop")
    yield b"data: [DONE]\n\n"


def _event(turn: Turn, delta: dict[str, str], reason: str | None) -> bytes:
    choice = {"index": 0, "delta": delta, "finish_reason": reason}
    return f"data: {json.dumps({**_frame(turn, 'chat.completion.chunk'), 'choices': [choice]})}\n\n".encode()


def _frame(turn: Turn, kind: str) -> dict[str, Any]:
    return {"id": f"chatcmpl-{turn.id}", "object": kind, "created": int(time.time()), "model": NAME}
