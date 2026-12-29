"""Speech, from the service of cpu-voice: sound to text and text to sound. Speech runs on the CPU, never here."""

import json
import subprocess
import urllib.error
import urllib.parse
import urllib.request
from collections import OrderedDict
from dataclasses import dataclass, field
from functools import lru_cache
from threading import Lock

HEAR_SECONDS = 120.0
SPEAK_SECONDS = 60.0
MOST_KEPT = 200
MOST_SOUND_BYTES = 32 * 1024 * 1024


class VoiceError(Exception):
    """No text or no sound. str() says why in a few words."""


@dataclass(frozen=True)
class Spoken:
    """A WAV file and how long it lasts."""

    wav: bytes
    seconds: float


@dataclass
class Voice:
    """The speech service at `url`. Sounds are kept in memory: the same sentence is made only once."""

    url: str
    name: str = ""
    _kept: "OrderedDict[str, Spoken]" = field(default_factory=OrderedDict, repr=False)
    _lock: Lock = field(default_factory=Lock, repr=False)

    def transcribe(self, audio: bytes, content_type: str) -> str:
        """What is said in `audio`, "" for silence. Raises VoiceError."""
        body, _ = self._post("/transcribe", audio, content_type, HEAR_SECONDS)
        try:
            text = json.loads(body)["text"]
        except (ValueError, KeyError, TypeError) as error:
            raise VoiceError("the speech service gave an answer that cannot be read") from error
        return " ".join(str(text).split())

    def speak(self, text: str) -> Spoken:
        """`text` as sound. Raises VoiceError."""
        with self._lock:
            kept = self._kept.get(text)
            if kept is not None:
                self._kept.move_to_end(text)
                return kept
        order = {"text": text, "voice": self.name} if self.name else {"text": text}
        wav, headers = self._post("/speak", json.dumps(order).encode(), "application/json", SPEAK_SECONDS)
        try:
            spoken = Spoken(wav, round(float(headers.get("x-seconds", "0")), 2))
        except ValueError as error:
            raise VoiceError("the speech service did not say how long the sound is") from error
        with self._lock:
            self._kept[text] = spoken
            while len(self._kept) > MOST_KEPT:
                self._kept.popitem(last=False)
        return spoken

    def is_up(self) -> bool:
        """Whether the service answers."""
        try:
            with urllib.request.urlopen(f"{self.url}/health", timeout=2) as answer:  # noqa: S310
                return bool(answer.status == 200)
        except OSError:
            return False

    def _post(
        self, path: str, body: bytes, content_type: str, seconds: float
    ) -> tuple[bytes, dict[str, str]]:
        request = urllib.request.Request(self.url + path, body, {"Content-Type": content_type})  # noqa: S310
        try:
            with urllib.request.urlopen(request, timeout=seconds) as answer:  # noqa: S310
                headers = {name.lower(): value for name, value in answer.headers.items()}
                return answer.read(MOST_SOUND_BYTES), headers
        except urllib.error.HTTPError as error:
            raise VoiceError(_sentence(error)) from error
        except OSError as error:
            raise VoiceError("the speech service does not answer") from error


def _sentence(error: urllib.error.HTTPError) -> str:
    try:
        said = json.loads(error.read(4096)).get("error")
    except (OSError, ValueError, AttributeError):
        said = None
    return str(said)[:200] if said else f"the speech service answered {error.code}"


@lru_cache(maxsize=MOST_KEPT)
def as_opus(wav: bytes) -> bytes:
    """`wav` as Ogg Opus, a tenth of the size, for slow links. Raises VoiceError."""
    command = ["ffmpeg", "-v", "error", "-i", "-", "-c:a", "libopus", "-b:a", "32k", "-f", "ogg", "-"]
    try:
        done = subprocess.run(command, input=wav, capture_output=True, timeout=10, check=True)
    except (OSError, subprocess.SubprocessError) as error:
        raise VoiceError("the sound cannot be made small") from error
    return done.stdout
