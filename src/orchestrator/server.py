"""The sockets: Python's own HTTP server on 127.0.0.1, one thread for each request."""

import logging
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

from orchestrator.web import Answer, Request, Site, as_json

ADDRESS = "127.0.0.1"
SOCKET_TIMEOUT_SECONDS = 30
SECURITY_HEADERS = (
    (
        "Content-Security-Policy",
        "default-src 'self'; media-src 'self' blob:; object-src 'none'; base-uri 'none'; form-action 'none'; "
        "frame-ancestors 'none'",
    ),
    ("X-Content-Type-Options", "nosniff"),
    ("X-Frame-Options", "DENY"),
    ("Referrer-Policy", "no-referrer"),
    ("Cross-Origin-Resource-Policy", "same-origin"),
)

log = logging.getLogger(__name__)


class _Handler(BaseHTTPRequestHandler):
    server: "VoiceDoor"
    timeout = SOCKET_TIMEOUT_SECONDS

    def version_string(self) -> str:
        return "orchestrator"

    def log_message(self, format: str, *args: Any) -> None:
        log.debug(format, *args)

    def send_error(self, code: int, message: str | None = None, explain: str | None = None) -> None:
        self._send(as_json({"error": message or "this request cannot be read"}, code))

    def _handle(self) -> None:
        request = Request(self.command, self.path, self._lower_case_headers(), self._read_body)
        self._send(self.server.site.answer(request))

    do_GET = do_HEAD = do_POST = _handle  # noqa: N815  the names that Python's server calls
    do_PUT = do_DELETE = do_PATCH = do_OPTIONS = _handle  # noqa: N815

    def _lower_case_headers(self) -> dict[str, str]:
        names = dict.fromkeys(name.lower() for name in self.headers)
        return {name: ", ".join(map(str, self.headers.get_all(name) or [])) for name in names}

    def _read_body(self, size: int) -> bytes:
        body = self.rfile.read(size)
        if len(body) < size:
            raise ConnectionResetError("the client stopped sending")
        return body

    def _send(self, answer: Answer) -> None:
        self.close_connection = True  # a refused body may not have been read
        try:
            self.send_response(answer.status)
            headers = (*SECURITY_HEADERS, ("Content-Type", answer.content_type), *answer.headers)
            for name, value in headers:
                self.send_header(name, value)
            self.send_header("Content-Length", str(len(answer.body)))
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(answer.body)
        except (ConnectionError, TimeoutError):
            return


class VoiceDoor(ThreadingHTTPServer):
    """The server. Port 0 takes any free one, for tests."""

    daemon_threads = True

    def __init__(self, site: Site, port: int) -> None:
        super().__init__((ADDRESS, port), _Handler)
        self.site = site

    def handle_error(self, request: Any, client_address: Any) -> None:
        """A client that went away is not an error."""
        if isinstance(sys.exc_info()[1], ConnectionError | TimeoutError):
            return
        log.exception("unexpected error in a connection")
