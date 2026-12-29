"""Write a file so that it is complete or absent, also after a power cut."""

import os
import tempfile
from pathlib import Path


def write_atomically(destination: Path, content: bytes) -> None:
    """Write `content` to `destination` via a temporary file in the same folder, flushed and renamed.

    On an OSError the temporary file is removed and the error is passed on; an older file stays as it was.
    """
    temporary_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="wb", dir=destination.parent, prefix=f".{destination.stem}-", suffix=".tmp", delete=False
        ) as handle:
            temporary_path = Path(handle.name)
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary_path, destination)
    except OSError:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)
        raise
