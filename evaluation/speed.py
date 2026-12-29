"""Measure the time from the end of speech to the first sound, on the running service with real speech.

    python3 evaluation/speed.py --rounds 5

Each sentence is spoken by the speech service, sent to /api/hear as a phone would send it, and followed to its end.
Results are added to results/speed.jsonl.
"""

import argparse
import json
import statistics
import time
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


def ask(client: Client, sound: bytes) -> dict:
    began = time.monotonic()
    turn = client.call(f"/api/hear?session=speed-{time.time_ns()}&speak=1", sound, "audio/wav")
    seen: dict[str, float] = {}

    def see(turn: dict) -> None:
        now = time.monotonic() - began
        if turn["sounds"]:
            seen.setdefault("first_sound", now)
        if any(sound["kind"] != "progress" for sound in turn["sounds"]):
            seen.setdefault("first_answer_sound", now)

    turn = client.follow(turn, see)
    return {
        **{key: round(value, 2) for key, value in seen.items()},
        "marks": turn["marks"],
        "heard": turn["heard"],
        "text": turn["text"][:120],
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--rounds", type=int, default=3)
    parser.add_argument("--port", type=int, default=9960)
    given = parser.parse_args()
    client = Client(given.port, "speed")
    out = Path(__file__).parent / "results" / "speed.jsonl"
    for kind, sentences in SENTENCES.items():
        rows = []
        for _ in range(given.rounds):
            for sentence in sentences:
                row = {"kind": kind, "said": sentence, "at": datetime.now(UTC).isoformat(timespec="seconds")}
                rows.append(row | ask(client, spoken(sentence)))
                with out.open("a") as handle:
                    handle.write(json.dumps(rows[-1], ensure_ascii=False) + "\n")
        for key in ("first_sound", "first_answer_sound"):
            numbers = sorted(row[key] for row in rows if key in row)
            if numbers:
                print(
                    f"{kind:20} {key:20} median {statistics.median(numbers):5.2f} s, slowest {numbers[-1]:5.2f} s, {len(numbers)} times"
                )


if __name__ == "__main__":
    main()
