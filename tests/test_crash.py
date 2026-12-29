"""The real program, killed without warning in the middle of its work, and started again."""

import signal
import socket
import subprocess
import sys
import time

import pytest

from orchestrator.client import Client, ClientError

AGENT = """
import json, pathlib, sys, time
order = json.loads(sys.stdin.read())
log = pathlib.Path(sys.argv[1])
with log.open("a") as handle:
    handle.write(f"{order['request']}|{order['confirmed']}\\n")
if "door" in order["request"] and not order["confirmed"]:
    print(json.dumps({"confirm": {"id": "unlock", "text": "Unlock the door?", "tap": True}}), flush=True)
else:
    print(json.dumps({"activity": "Working"}), flush=True)
    time.sleep(15)
"""


class Service:
    def __init__(self, folder) -> None:
        self.folder = folder
        with socket.socket() as free:
            free.bind(("127.0.0.1", 0))
            self.port = free.getsockname()[1]
        (folder / "agent.py").write_text(AGENT)
        (folder / "agents.toml").write_text(
            f'[[agent]]\nid = "home"\nname = "Home"\ngood_for = "x"\nphrases = ["open the door", "look *"]\n'
            f'command = ["{sys.executable}", "{folder}/agent.py", "{folder}/calls"]\n'
        )
        (folder / "settings.toml").write_text(
            f'port = {self.port}\nspeech_url = "http://127.0.0.1:1"\nmodel_url = "http://127.0.0.1:1"\nmeaning = "none"\n'
        )
        self.client = Client(self.port, "s")
        self.start()

    def start(self) -> None:
        command = [
            sys.executable,
            "-m",
            "orchestrator",
            "serve",
            "--config",
            str(self.folder / "settings.toml"),
        ]
        self.program = subprocess.Popen(command, stderr=subprocess.DEVNULL)
        for _ in range(200):
            try:
                self.client.call("/health")
                return
            except ClientError:
                time.sleep(0.05)
        raise AssertionError("the service did not start")

    def pull_the_plug(self) -> None:
        self.program.send_signal(signal.SIGKILL)
        self.program.wait()

    def until(self, turn, state):
        for _ in range(200):
            turn = self.client.call(f"/api/turns/{turn['id']}")
            if turn["state"] == state and all(
                s["activity"] != "" or state != "working" for s in turn["steps"]
            ):
                return turn
            time.sleep(0.02)
        raise AssertionError(turn)

    def calls(self) -> list[str]:
        return (self.folder / "calls").read_text().splitlines()


@pytest.fixture
def service(tmp_path):
    service = Service(tmp_path)
    yield service
    service.pull_the_plug()


def test_work_that_was_cut_off_is_lost_and_said_to_be(service):
    turn = service.until(service.client.say("look at the garden"), "working")
    service.pull_the_plug()
    service.start()
    turn = service.until(turn, "done")
    assert turn["lost"] == "lost"
    assert turn["text"] == "Home was cut off when the server stopped. Ask again if you still want it."
    (news,) = service.client.call("/api/news")["items"]
    assert news["turn"] == turn["id"]
    assert service.calls() == ["look at the garden|None"]


def test_a_question_survives_and_an_action_that_was_cut_off_is_never_repeated(service):
    turn = service.until(service.client.say("open the door"), "confirm")
    service.pull_the_plug()
    service.start()
    turn = service.until(turn, "confirm")
    assert service.calls() == ["open the door|None"]
    body = f'{{"id": "{turn["confirm"]["id"]}", "yes": true}}'.encode()
    service.client.call(f"/api/turns/{turn['id']}/confirm", body)
    service.until(turn, "working")
    service.pull_the_plug()
    for _ in range(2):
        service.start()
        turn = service.until(turn, "failed")
        assert turn["lost"] == "unknown"
        assert turn["text"] == (
            "The server stopped while I was doing this: Unlock the door? I do not know whether it was done. Please check."
        )
        assert service.client.call(f"/api/turns/{turn['id']}/confirm", body)["state"] == "failed"
        service.pull_the_plug()
    assert service.calls() == ["open the door|None", "open the door|unlock"]
    service.start()


def test_a_request_whose_answer_was_lost_is_sent_again_and_done_once(service):
    """The power goes after the turn was written and before the answer was sent."""
    path = f"/api/say?key={'0f' * 16}"
    body = b'{"text": "look at the garden", "session": "s"}'
    head = (
        f"POST {path} HTTP/1.1\r\nHost: 127.0.0.1:{service.port}\r\nOrigin: http://127.0.0.1:{service.port}\r\n"
        f"X-Orchestrator: 1\r\nContent-Type: application/json\r\nContent-Length: {len(body)}\r\n\r\n"
    )
    with socket.create_connection(("127.0.0.1", service.port)) as link:
        link.sendall(head.encode() + body)
        while not list(service.folder.glob("data/turns/*/*.json")):
            time.sleep(0.001)
        service.pull_the_plug()
    (file,) = service.folder.glob("data/turns/*/*.json")
    service.start()
    turn = service.client.call(path, body)
    assert turn["id"] == file.stem
    assert len(list(service.folder.glob("data/turns/*/*.json"))) == 1
    service.until(turn, "working" if not turn["lost"] else "done")
    assert len(service.calls()) == 1
