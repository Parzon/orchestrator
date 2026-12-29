"""Decide whether a request may be answered at all, before anything looks at what it asks for.

Any web page open in a browser of the owner can send requests to this service. Three things keep them out: the exact
Host (a foreign name that resolves to this machine is refused), the Origin that browsers add to every POST, and a
header that a foreign page cannot send without permission. The same rules as in Flight Deck, plus sound as a body.
"""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass

HEADER = "x-orchestrator"
MOST_JSON_BYTES = 64 * 1024
MOST_SOUND_BYTES = 30_000_000
"""What the speech service takes: five minutes of sound."""

METHODS = ("GET", "HEAD", "POST")


@dataclass(frozen=True)
class Refusal:
    """Why a request is not answered: the HTTP status, and a sentence for the JSON body."""

    status: int
    error: str


def allowed_hosts(port: int, extra_hosts: Iterable[str]) -> frozenset[str]:
    """The Host values that are answered, in lower case: this machine with `port`, and `extra_hosts` as they are.

    An extra host without a port means without a port: `tailscale serve` uses the standard one, which browsers leave
    out.
    """
    return frozenset(host.lower() for host in (f"127.0.0.1:{port}", f"localhost:{port}", *extra_hosts))


def check_request(
    method: str, headers: Mapping[str, str], hosts: frozenset[str], takes_sound: bool = False
) -> Refusal | None:
    """None when the request may be answered, else why not. `headers` has lower-case names; a header that was sent
    twice arrives as both values joined by ", ", so that a second Host or Origin never slips through.

    For a POST: Origin must be this Host, HEADER must be "1", Content-Length must be there and small enough, and the
    body must be JSON, or sound when `takes_sound`.
    """
    host = headers.get("host", "").lower()
    if host not in hosts:
        return Refusal(403, "this host name is not allowed")
    if method not in METHODS:
        return Refusal(405, "this method is not allowed")
    if method != "POST":
        return None
    if headers.get("origin", "").lower() not in (f"http://{host}", f"https://{host}"):
        return Refusal(403, "the Origin is not this service")
    if headers.get(HEADER) != "1":
        return Refusal(403, "the header X-Orchestrator is missing")
    return check_body(headers, takes_sound, MOST_SOUND_BYTES if takes_sound else MOST_JSON_BYTES)


def check_body(headers: Mapping[str, str], takes_sound: bool, most_bytes: int) -> Refusal | None:
    """None when the body announced by `headers` may be read, else why not."""
    kind = headers.get("content-type", "").split(";", 1)[0].strip().lower()
    is_sound = kind.startswith(("audio/", "video/")) or kind == "application/octet-stream"
    if takes_sound and not is_sound:
        return Refusal(415, "the body must be sound: audio/..., or application/octet-stream")
    if not takes_sound and kind != "application/json":
        return Refusal(415, "the body must be application/json")
    length = headers.get("content-length", "")
    if "transfer-encoding" in headers or not (length.isascii() and length.isdigit()):
        return Refusal(411, "Content-Length is missing")
    if len(length) > 12 or int(length) > most_bytes:
        return Refusal(413, "the body is too large")
    return None
