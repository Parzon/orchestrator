"""The files of the app, from a folder on disk. Nothing outside that folder can be read."""

from dataclasses import dataclass
from pathlib import Path
from urllib.parse import unquote

CONTENT_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".webmanifest": "application/manifest+json; charset=utf-8",
    ".txt": "text/plain; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".ico": "image/x-icon",
    ".woff2": "font/woff2",
    ".wav": "audio/wav",
    ".mp3": "audio/mpeg",
}


@dataclass(frozen=True)
class Page:
    """A file as it is sent."""

    content_type: str
    body: bytes
    cache: str


def page(folder: Path, path: str) -> Page | None:
    """The file at the percent-encoded URL path `path`; a path that ends in "/" means its index.html.

    None for everything that is not a regular file inside `folder` once ".." and symbolic links have been followed,
    and for any part that starts with a dot. It looks the same whether or not something exists outside.
    """
    decoded = unquote(path)
    parts = [part for part in decoded.split("/") if part]
    if any(part.startswith(".") for part in parts) or "\x00" in decoded:
        return None
    if decoded.endswith("/"):
        parts.append("index.html")
    try:
        root = folder.resolve()
        file = root.joinpath(*parts).resolve()
        if not file.is_relative_to(root) or not file.is_file():
            return None
        body = file.read_bytes()
    except (OSError, RuntimeError, ValueError):
        return None
    cache = "max-age=31536000, immutable" if file.suffix == ".woff2" else "no-cache"
    return Page(CONTENT_TYPES.get(file.suffix.lower(), "application/octet-stream"), body, cache)
