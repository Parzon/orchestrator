"""The language model, over HTTP: one short answer in a fixed JSON shape, piece by piece as it is written.

Two ways, chosen by looking at the model's own prompt format. When the format lets us start the answer, thinking is
skipped: the prompt is built by the server (/apply-template) and continued at the answer (/completion). Otherwise the
normal chat call is used with little thinking. The first way saves some 60 tokens, which are seconds.
"""

import json
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from http.client import HTTPConnection, HTTPException, HTTPResponse
from socket import SHUT_RDWR
from typing import Any
from urllib.parse import urlsplit
from urllib.request import urlopen

DIRECT_FORMATS = {"<|start|>assistant": " to=user<|message|>"}
"""How a prompt ends when the model's turn begins, and what to add so that it answers at once."""

MOST_ANSWER_TOKENS = 400
CONNECT_SECONDS = 5.0


class ModelError(Exception):
    """The model gave no usable answer. str() says why in a few words."""


@dataclass
class Timing:
    """What the server says about a finished call, in milliseconds, without the time in the line."""

    prompt_ms: float = 0.0
    written_ms: float = 0.0
    written_tokens: int = 0
    raw: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class Model:
    """The model server at `url`, for example http://127.0.0.1:9931. `think` forces the chat call.

    Whatever model is loaded there answers; its name is asked for and never assumed.
    """

    url: str
    think: bool = False

    def stream(
        self,
        messages: Sequence[dict[str, str]],
        schema: dict[str, Any],
        timeout_seconds: float,
        opened: Callable[[Callable[[], None]], None] = lambda close: None,
        timing: Timing | None = None,
    ) -> Iterator[str]:
        """The pieces of the answer. `opened` receives a function that ends the call from another thread.

        `timeout_seconds` is the longest silence: waiting in the line counts. Raises ModelError for every failure.
        """
        prompt = None if self.think else self._direct_prompt(messages)
        body: dict[str, Any] = {"stream": True, "temperature": 0.2, "cache_prompt": True}
        if prompt is not None:
            path = "/completion"
            body |= {"prompt": prompt, "json_schema": schema, "n_predict": MOST_ANSWER_TOKENS}
        else:
            path = "/v1/chat/completions"
            shape = {"name": "decision", "strict": True, "schema": schema}
            body |= {"model": self.loaded(), "messages": list(messages), "reasoning_effort": "low"}
            body |= {"response_format": {"type": "json_schema", "json_schema": shape}}
            body |= {"max_tokens": 4 * MOST_ANSWER_TOKENS}
        yield from self._pieces(path, body, timeout_seconds, opened, timing)

    def loaded(self) -> str:
        """The name of the model that is loaded now. Raises ModelError."""
        try:
            with urlopen(f"{self.url}/v1/models", timeout=CONNECT_SECONDS) as answer:  # noqa: S310
                return str(json.load(answer)["data"][0]["id"])
        except (OSError, ValueError, KeyError, IndexError, TypeError) as error:
            raise ModelError("the model server is not running") from error

    def is_up(self) -> bool:
        """Whether the server answers and has a model loaded."""
        try:
            with urlopen(f"{self.url}/health", timeout=2) as answer:  # noqa: S310
                return bool(answer.status == 200)
        except OSError:
            return False

    def _direct_prompt(self, messages: Sequence[dict[str, str]]) -> str | None:
        """The whole prompt up to the first letter of the answer, or None when the format is not known."""
        question = {"messages": list(messages), "reasoning_effort": "low"}
        try:
            with self._post("/apply-template", question, CONNECT_SECONDS) as answer:
                prompt = str(json.load(answer)["prompt"])
        except (ModelError, OSError, ValueError, KeyError):
            return None
        start = next((DIRECT_FORMATS[ending] for ending in DIRECT_FORMATS if prompt.endswith(ending)), None)
        return None if start is None else prompt + start

    @contextmanager
    def _post(
        self,
        path: str,
        body: dict[str, Any],
        timeout_seconds: float,
        opened: Callable[[Callable[[], None]], None] = lambda close: None,
    ) -> Iterator[HTTPResponse]:
        """The answer to a POST. `opened` gets the way to end it, before the server has said anything."""
        address = urlsplit(self.url)
        connection = HTTPConnection(address.hostname or "", address.port or 80, timeout=timeout_seconds)
        try:
            connection.connect()
            opened(lambda: _hang_up(connection))
            connection.request("POST", path, json.dumps(body), {"Content-Type": "application/json"})
            answer = connection.getresponse()
            if answer.status != 200:
                raise ModelError(f"the model server answered {answer.status}")
            yield answer
        except ConnectionRefusedError as error:
            raise ModelError("the model server is not running") from error
        except TimeoutError as error:
            raise ModelError("the model is busy") from error
        except (OSError, HTTPException, ValueError, AttributeError) as error:
            raise ModelError("the model's answer was cut off") from error
        finally:
            connection.close()

    def _pieces(
        self,
        path: str,
        body: dict[str, Any],
        timeout_seconds: float,
        opened: Callable[[Callable[[], None]], None],
        timing: Timing | None,
    ) -> Iterator[str]:
        with self._post(path, body, timeout_seconds, opened) as answer:
            for line in answer:
                if not line.startswith(b"data: ") or line.strip() == b"data: [DONE]":
                    continue
                event = json.loads(line[6:])
                if timing is not None and isinstance(event.get("timings"), dict):
                    _fill(timing, event["timings"])
                piece = _piece_of(event)
                if piece:
                    yield piece


def _hang_up(connection: HTTPConnection) -> None:
    """End a call that another thread waits for. The server sees it and takes the question out of its line."""
    if connection.sock is None:
        return
    try:
        connection.sock.shutdown(SHUT_RDWR)
    except OSError:
        return  # it has ended by itself


def _piece_of(event: dict[str, Any]) -> str:
    if "content" in event:
        return str(event["content"] or "")
    choices = event.get("choices") or [{}]
    return str(choices[0].get("delta", {}).get("content") or "")


def _fill(timing: Timing, numbers: dict[str, Any]) -> None:
    timing.prompt_ms = float(numbers.get("prompt_ms", 0))
    timing.written_ms = float(numbers.get("predicted_ms", 0))
    timing.written_tokens = int(numbers.get("predicted_n", 0))
    timing.raw = numbers
