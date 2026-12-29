"""The service over a real socket, as an app sees it."""

import http.client
import json
import socket
import threading
import urllib.error
import urllib.request

import pytest
from helpers import World, agent, waits_for

from orchestrator.guard import allowed_hosts
from orchestrator.server import VoiceDoor
from orchestrator.voice import Spoken
from orchestrator.web import Site


class App:
    def __init__(self, port: int) -> None:
        self.home = f"http://127.0.0.1:{port}"

    def call(self, path, body=None, raw=False, **headers):
        if isinstance(body, dict):
            body = json.dumps(body).encode()
        sent = {"Origin": self.home, "X-Orchestrator": "1", "Content-Type": "application/json"}
        sent |= {name.replace("_", "-"): value for name, value in headers.items()}
        request = urllib.request.Request(self.home + path, body, {k: v for k, v in sent.items() if v})
        try:
            with urllib.request.urlopen(request, timeout=10) as answer:
                return answer.status, answer.read() if raw else json.load(answer)
        except urllib.error.HTTPError as error:
            return error.code, json.load(error)

    def finish(self, turn):
        while turn["state"] in ("hearing", "thinking", "working") or not turn["sounds_complete"]:
            _, turn = self.call(f"/api/turns/{turn['id']}?after={turn['version']}")
        return turn


@pytest.fixture
def world(tmp_path):
    world = World(tmp_path, agent("server", "status"), agent("post", "write", slow=True))
    world.answers = {"server": lambda *_: "All is well.", "post": lambda *_: "Written."}
    return world


@pytest.fixture
def app(world, tmp_path):
    (tmp_path / "web").mkdir()
    (tmp_path / "web" / "index.html").write_text("<p>app")
    (tmp_path / "secret.txt").write_text("secret")
    hosts: set[str] = set()
    speak = lambda text: Spoken(f"wav of {text}".encode(), 1.0)  # noqa: E731
    site = Site(
        world.conductor, lambda: world.house.registry, speak, lambda: {"ok": True}, tmp_path / "web", hosts
    )
    door = VoiceDoor(site, 0)
    hosts.update(allowed_hosts(door.server_address[1], ["home.example.ts.net"]))
    threading.Thread(target=door.serve_forever, args=(0.01,), daemon=True).start()
    yield App(door.server_address[1])
    door.shutdown()
    door.server_close()


def test_say_follow_and_fetch_the_sounds(app):
    status, turn = app.call("/api/say", {"text": "status", "session": "s", "speak": True})
    assert (status, turn["heard"]) == (201, "status")
    turn = app.finish(turn)
    assert (turn["state"], turn["text"], turn["confirm"]) == ("done", "All is well.", None)
    assert turn["steps"] == [{"agent": "server", "name": "Server", "activity": "", "state": "done"}]
    assert [sound["text"] for sound in turn["sounds"]] == ["All is well."]
    assert app.call(f"/api/turns/{turn['id']}/sounds/0", raw=True) == (200, b"wav of All is well.")
    assert app.call(f"/api/turns/{turn['id']}/sounds/1")[0] == 404


def test_hear(app, world):
    world.hears = "status"
    status, turn = app.call("/api/hear?session=s&speak=1", b"sound", Content_Type="audio/mp4")
    assert (status, turn["state"]) == (201, "hearing")
    assert app.finish(turn)["heard"] == "status"


def test_a_get_with_a_version_waits_until_something_is_newer(app, world):
    ready = threading.Event()
    world.answers["server"] = waits_for(ready)
    _, turn = app.call("/api/say", {"text": "status"})
    threading.Timer(0.1, ready.set).start()
    assert app.finish(turn)["text"] == "Done."
    _, turn = app.call(f"/api/turns/{turn['id']}?after=999&wait=0")
    assert turn["state"] == "done"


def test_a_client_that_goes_away_while_it_waits_does_no_harm(app, world):
    ready = threading.Event()
    world.answers["server"] = waits_for(ready)
    said = f"/api/say?key={'ab' * 16}"
    status, turn = app.call(said, {"text": "status"})
    assert status == 201
    port = int(app.home.rsplit(":", 1)[1])
    for path in (
        f"/api/turns/{turn['id']}?after=99",
        f"/api/turns/{turn['id']}/sounds/0?wait=20",
        "/api/news?after=0",
    ):
        with socket.create_connection(("127.0.0.1", port)) as link:
            link.sendall(f"GET {path} HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\n\r\n".encode())
    status, again = app.call(said, {"text": "status"})
    assert (status, again["id"]) == (200, turn["id"])
    assert app.call(said, {"text": "write"})[0] == 409
    assert app.call("/api/say?key=k-1", {"text": "status"})[0] == 400
    ready.set()
    assert app.finish(again)["text"] == "Done."


def test_a_sound_may_be_asked_for_before_it_exists(app, world):
    ready = threading.Event()
    world.answers["server"] = waits_for(ready)
    _, turn = app.call("/api/say", {"text": "status", "speak": True})
    threading.Timer(0.1, ready.set).start()
    assert app.call(f"/api/turns/{turn['id']}/sounds/0?wait=5", raw=True) == (200, b"wav of Done.")
    assert app.call(f"/api/turns/{turn['id']}/sounds/1?wait=5")[0] == 404


def test_the_agents_own_name_of_an_action_stays_inside(app, world):
    from orchestrator.agents import Outcome

    world.answers["server"] = lambda *_: Outcome(question="Really?", action="secret-action", tap=True)
    _, turn = app.call("/api/say", {"text": "status"})
    turn = app.finish(turn)
    assert turn["confirm"]["text"] == "Really?"
    assert "secret-action" not in json.dumps(turn)
    assert app.call(f"/api/turns/{turn['id']}/confirm", {"id": "secret-action", "yes": True})[0] == 409
    assert (
        app.call(f"/api/turns/{turn['id']}/confirm", {"id": turn["confirm"]["id"], "yes": "true"})[0] == 400
    )
    status, _ = app.call(f"/api/turns/{turn['id']}/confirm", {"id": turn["confirm"]["id"], "yes": False})
    assert status == 200


def test_news_is_claimed_by_one_device_and_gone_once_played(app):
    app.call("/api/say", {"text": "write"})
    _, news = app.call("/api/news?after=0")
    (item,) = news["items"]
    assert item["agents"] == ["Post"]
    number = item["n"]
    assert app.call(f"/api/news/{number}/claim", {"device": "iphone"})[0] == 200
    assert app.call(f"/api/news/{number}/claim", {"device": "kitchen"})[0] == 409
    app.call(f"/api/news/{number}/played", {"n": 0, "event": "started", "device": "iphone"})
    assert app.call("/api/news")[1]["items"] == []
    assert app.call("/api/news/5/claim", {"device": "iphone"})[0] == 404


def test_jobs_have_their_own_states_and_can_be_stopped(app, world):
    world.answers["post"] = waits_for(threading.Event())
    app.finish(app.call("/api/say", {"text": "write"})[1])
    (job,) = app.call("/api/jobs")[1]["jobs"]
    assert job["state"] in ("queued", "running")
    app.call(f"/api/jobs/{job['id']}/stop", {})
    assert app.call("/api/jobs")[1]["jobs"][0]["state"] == "stopped"


def test_the_app_is_served_and_nothing_outside_its_folder(app):
    assert app.call("/", raw=True) == (200, b"<p>app")
    for path in ("/../secret.txt", "/%2e%2e/secret.txt", "/.git/config", "/nothing.js"):
        assert app.call(path)[0] == 404


@pytest.mark.parametrize(
    ("headers", "status"),
    [
        ({"Origin": "https://evil.example"}, 403),
        ({"Origin": None}, 403),
        ({"X_Orchestrator": None}, 403),
        ({"Host": "evil.example"}, 403),
        ({"Content_Type": "text/plain"}, 415),
    ],
)
def test_a_foreign_page_cannot_ask(app, headers, status):
    assert app.call("/api/say", {"text": "status"}, **headers)[0] == status


def test_a_connection_stays_open_unless_a_body_was_left(app):
    connection = http.client.HTTPConnection(app.home.removeprefix("http://"))
    headers = {"Origin": app.home, "X-Orchestrator": "1", "Content-Type": "application/json"}
    for _ in range(3):
        connection.request("POST", "/api/say", b'{"text": "status"}', headers)
        answer = connection.getresponse()
        assert (answer.status, answer.will_close) == (201, False)
        answer.read()
    connection.request("POST", "/api/say", b'{"text": "status"}', {**headers, "Origin": "http://evil"})
    answer = connection.getresponse()
    assert (answer.status, answer.will_close) == (403, True)
    connection.close()


def test_the_name_of_the_private_network_is_allowed(app):
    host = "home.example.ts.net"
    assert app.call("/api/say", {"text": "status"}, Host=host, Origin=f"https://{host}")[0] == 201


@pytest.mark.parametrize(
    ("path", "body", "status"),
    [
        ("/api/say", b"{", 400),
        ("/api/say", b"[]", 400),
        ("/api/say", {"text": 5}, 400),
        ("/api/say", {"text": "x", "session": "../x"}, 400),
        ("/api/say", {"text": "\ud83d"}, 400),
        ("/api/say", {"text": " "}, 400),
        ("/api/turns/20261229-060000-00000000/stop", {}, 404),
        ("/api/turns/20261229-060000-00000000/played", {"event": "sung"}, 400),
        ("/api/agents", {}, 405),
    ],
)
def test_what_cannot_be_done_is_refused_with_a_reason(app, path, body, status):
    code, answer = app.call(path, body)
    assert code == status
    assert answer["error"]


def test_agents_are_listed_without_their_commands(app):
    agents = app.call("/api/agents")[1]["agents"]
    assert [a["id"] for a in agents] == ["server", "post"]
    assert "command" not in agents[0]


def chat(*said, **more):
    messages = [
        {"role": "system", "content": "be nice"},
        *({"role": "user", "content": text} for text in said),
    ]
    return {"model": "voice", "messages": messages, **more}


BARE = {"Origin": None, "X_Orchestrator": None}


def test_the_second_door_answers_programs_that_know_openai(app):
    assert app.call("/v1/models", **BARE)[1]["data"][0]["id"] == "voice"
    status, answer = app.call("/v1/chat/completions", chat("hello", "status"), **BARE)
    assert status == 200
    assert answer["choices"][0]["message"]["content"] == "All is well."


def test_the_second_door_streams(app):
    _, raw = app.call("/v1/chat/completions", chat("status", stream=True), raw=True, **BARE)
    lines = [line[6:] for line in raw.decode().split("\n\n") if line]
    assert lines[-1] == "[DONE]"
    choices = [json.loads(line)["choices"][0] for line in lines[:-1]]
    assert "".join(choice["delta"].get("content", "") for choice in choices) == "All is well."
    assert choices[-1]["finish_reason"] == "stop"


def test_what_needs_a_tap_cannot_be_confirmed_through_the_second_door(app, world):
    from orchestrator.agents import Outcome

    done = []

    def door(order, watch, stop):
        if order.confirmed:
            done.append(order.confirmed)
        return Outcome(question="Unlock the door?", action="unlock", tap=True)

    world.answers["server"] = door
    _, first = app.call("/v1/chat/completions", chat("status"), **BARE)
    assert first["choices"][0]["message"]["content"] == "Please confirm in the app: Unlock the door?"
    _, second = app.call("/v1/chat/completions", chat("status", "yes"), **BARE)
    assert second["choices"][0]["message"]["content"] == "This needs a tap on the screen."
    assert done == []


def test_what_takes_long_is_told_to_come_later(world):
    from orchestrator.openai_door import LATER, words

    ready = threading.Event()
    world.answers["server"] = waits_for(ready)
    turn = world.begin("status", "s", False)
    assert list(words(world.conductor, turn, seconds=0.1)) == [LATER]
    ready.set()


@pytest.mark.parametrize(
    ("headers", "status"),
    [
        ({"Origin": "https://evil.example"}, 403),
        ({"Content_Type": "text/plain"}, 415),
        ({"Host": "evil.example"}, 403),
    ],
)
def test_the_second_door_keeps_foreign_pages_out(app, headers, status):
    assert app.call("/v1/chat/completions", chat("status"), **{**BARE, **headers})[0] == status


@pytest.mark.parametrize("body", [{}, {"messages": "x"}, {"messages": [{"role": "user"}]}, {"messages": [5]}])
def test_the_second_door_without_words(app, body):
    assert app.call("/v1/chat/completions", body, **BARE)[0] == 400
