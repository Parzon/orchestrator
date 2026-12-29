"""Measure the time from the end of speech to the first sound, on the running service with real speech.

    python3 evaluation/speed.py --rounds 1 --delay-ms 50

Each sentence is spoken by the speech service, sent to /api/hear as a phone would send it, and the sound is fetched as
soon as it is there. `--delay-ms` is the time to the server and back; it is added by waiting half of it before each
request and half after each answer, on a connection that is open already. A sound that was
made before comes from memory: restart the service before each run for honest numbers. Results are added to results/speed.jsonl.
"""

import argparse
import json
import statistics
import time
import urllib.error
import urllib.request
from datetime import UTC, datetime
from pathlib import Path

from orchestrator.client import Client

SENTENCES = {
    "fixed phrase": [
        "Is the server okay?",
        "What is waiting for me?",
        "How is the night shift doing?",
        "What time is it?",
    ],
    "similarity": ["How busy is the graphics card right now?", "Which projects need no hardware at all?"],
    "model, one agent": [
        "The card, uh, is it hot or not?",
        "I want to know, that project with the drone, how far is it?",
    ],
    "model, two agents": ["Is anything broken, and what is on my list for today?"],
    "model, own answer": [
        "What is seventeen percent of two thousand four hundred?",
        "What does idempotent mean?",
    ],
}


def spoken(text: str) -> bytes:
    body = json.dumps({"text": text}).encode()
    request = urllib.request.Request(
        "http://127.0.0.1:9961/speak", body, {"Content-Type": "application/json"}
    )
    with urllib.request.urlopen(request, timeout=60) as answer:
        return answer.read()


def fetch(client: Client, path: str, delay: float) -> bytes:
    """A GET as from far away."""
    time.sleep(delay / 2)
    home = f"http://127.0.0.1:{client.port}"
    with urllib.request.urlopen(home + path, timeout=60) as answer:
        body = answer.read()
    time.sleep(delay / 2)
    return body


def ask(client: Client, sound: bytes, delay: float) -> dict:
    """The seconds until the first sound, and the first one of the answer, have arrived at the client."""
    began = time.monotonic()
    time.sleep(delay / 2)
    turn = client.call(f"/api/hear?session=speed-{time.time_ns()}&speak=1", sound, "audio/wav")
    time.sleep(delay / 2)
    seen: dict[str, float] = {}
    number = 0
    while "first_answer_sound" not in seen:
        try:
            fetch(client, f"/api/turns/{turn['id']}/sounds/{number}?wait=20", delay)
        except urllib.error.HTTPError:
            turn = json.loads(fetch(client, f"/api/turns/{turn['id']}", 0))
            if turn["sounds_complete"]:
                break
            continue
        now = time.monotonic() - began
        turn = json.loads(fetch(client, f"/api/turns/{turn['id']}", 0))  # only to know what kind it was
        seen.setdefault("first_sound", now)
        if turn["sounds"][number]["kind"] != "progress":
            seen["first_answer_sound"] = now
        number += 1
    turn = client.follow(turn, lambda turn: None)
    return {
        **{key: round(value, 2) for key, value in seen.items()},
        "marks": turn["marks"],
        "heard": turn["heard"],
        "text": turn["text"][:120],
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--rounds", type=int, default=1)
    parser.add_argument("--delay-ms", type=int, default=0)
    parser.add_argument("--only", help="one kind of sentence", choices=list(SENTENCES))
    parser.add_argument("--port", type=int, default=9960)
    parser.add_argument("--score", action="store_true", help="only show what was measured")
    given = parser.parse_args()
    out = Path(__file__).parent / "results" / "speed.jsonl"
    if not given.score:
        measure(given, out)
    rows = [json.loads(line) for line in out.open()]
    for kind, delay in dict.fromkeys((row["kind"], row["delay_ms"]) for row in rows):
        for key in ("first_sound", "first_answer_sound"):
            numbers = sorted(r[key] for r in rows if (r["kind"], r["delay_ms"]) == (kind, delay) and key in r)
            middle, last = statistics.median(numbers), numbers[-1]
            print(
                f"{kind:18} {delay:3} ms {key:19} median {middle:6.2f} s, slowest {last:6.2f} s ({len(numbers)})"
            )


def measure(given: argparse.Namespace, out: Path) -> None:
    client = Client(given.port, "speed")
    for kind, sentences in SENTENCES.items():
        if given.only not in (None, kind):
            continue
        for _ in range(given.rounds):
            for sentence in sentences:
                row = {"kind": kind, "said": sentence, "delay_ms": given.delay_ms}
                row["at"] = datetime.now(UTC).isoformat(timespec="seconds")
                row |= ask(client, spoken(sentence), given.delay_ms / 1000)
                with out.open("a") as handle:
                    handle.write(json.dumps(row, ensure_ascii=False) + "\n")


if __name__ == "__main__":
    main()
