# The HTTP side

For whoever builds an app, a room device or a script. The service listens on 127.0.0.1:9960; from elsewhere it is reached through `tailscale serve`.

**Every request** needs a Host that the service knows (`127.0.0.1:9960`, `localhost:9960`, and `extra_hosts` in the settings). **Every POST** also needs `Origin: http://HOST` or `https://HOST` (a browser adds it by itself, a script must) and `X-Orchestrator: 1`. Bodies are JSON unless stated. Errors are `{"error": "one sentence"}`.

| Request | Answer |
|---|---|
| `POST /api/say?key=K` `{"text", "session", "speak"}` | 201, the turn. `session` is 1 to 64 letters, digits, `-`, `_`: what belongs to one talk |
| `POST /api/hear?key=K&session=S&speak=1&device=D&started_ms_ago=N`, body: the recording (`audio/...`, up to 30 MB, 5 minutes) | 201, the turn |
| `GET /api/turns/ID?after=VERSION` | The turn as soon as its version is above VERSION, after 20 s at the latest. `&wait=5` for less, `&wait=0` or no `after` for at once |
| `GET /api/turns/ID/sounds/N?wait=20&as=opus` | `audio/wav`, or Ogg Opus with `as=opus`. With `wait` it may be asked for before it exists; 404 once it is certain that there will be none |
| `POST /api/turns/ID/played` `{"n", "event": "started" or "ended", "device"}` | Say so for every sound. A spoken yes and the memory of an interrupted answer depend on it |
| `POST /api/turns/ID/confirm` `{"id", "yes": true or false}` | The turn, working again. 409 when the question is not open any more |
| `POST /api/turns/ID/stop` `{}` | The turn, stopped with its agents |
| `GET /api/news?after=N` | `{"items", "last"}`: results nobody has heard. Waits up to 20 s for one when `after` is given |
| `POST /api/news/N/claim` `{"device"}` | 200: read it out, you have 20 s to begin. 409: another device does |
| `POST /api/news/N/played` | As for turns |
| `GET /api/jobs`, `POST /api/jobs/ID/stop` `{}` | Background work: `queued running waiting done failed stopped lost unknown`. A job's id is a turn's id |
| `GET /api/agents`, `GET /health` | Who can be asked; whether all is well |
| `GET /...` | The files of the app |

## Sent exactly once
`key` is 32 hexadecimal digits that the client makes for each request and keeps until it has the turn. The key is written together with the turn, in one step, before the answer is sent. The same key again, also after a restart and for at least 24 hours, starts nothing: the answer is 200 (not 201) with the turn as it is. The same key with other content is 409. `/health` says `"remembers_keys": true`. `confirm`, `stop`, `played` and `claim` may simply be repeated: the second time changes nothing.

## Far away
Connections stay open (HTTP/1.1). A waiting GET that was cut off is simply sent again. The fastest way to the first word: after 201 ask at once for `sounds/0?wait=20` and, while it plays, for the next one; follow the turn beside it.

## The second door: OpenAI's form
`GET /v1/models` (one model, `voice`) and `POST /v1/chat/completions`, whole or with `"stream": true`, for programs that know only that: Home Assistant, Open WebUI. No Origin and no `X-Orchestrator` are needed; the Host must be known, an Origin must be this service, and the body must be `application/json`, which keeps web pages of others out. Only the last message of the user is taken. After 25 seconds the answer is "I am still working on it" and the result becomes news. What needs a tap cannot be confirmed here: the answer names the question and points to the app.

## A turn

```json
{
  "id": "20261229-055230-8af01c22", "session": "phone", "kind": "turn", "at": "2026-12-29T05:52:30.101Z", "version": 9,
  "state": "done", "heard": "is the server okay",
  "steps": [{"agent": "server", "name": "Server", "activity": "Looking at the server", "state": "done"}],
  "text": "Everything is fine, and nothing failed since yesterday.", "show": "- The graphics card is at ...",
  "sounds": [{"n": 0, "seconds": 1.3, "text": "Everything is fine,", "kind": "answer"}], "sounds_complete": false,
  "confirm": null, "expects": null, "problem": null, "lost": "", "more": false, "news": null, "marks": {"decided": 3, "text": 99}
}
```

- `heard` is what was understood. When speech recognition wrote something else for a short word ("Now." for "No."), that is in `written`, otherwise "".
- `state`: `hearing thinking working` go on by themselves; `confirm` waits for the owner; `done failed stopped` are the end. Sounds may still come after `done`, until `sounds_complete`.
- `text` and `sounds` only grow at their end. Sounds have the `kind` `progress` ("One moment."), `answer` or `question`. Play them all, in order. **Not all of `text` is spoken:** two sentences of each agent, then "Say more for the rest." and `more` is true.
- `kind` becomes `work` when the turn goes on in the background, for example because the model is busy. The app may let go of it: the result comes as news. If the app still follows the turn and plays it, it is not news any more.
- `confirm` is `{"id", "text", "tap"}`. With `tap: true` only the button counts. `heard` and `text` are untrusted text: escape them. `show` is Markdown.
- `expects` is the number of seconds for which an agent waits for the owner's next words, or null: a good moment to listen again by itself, once.
- `marks` are milliseconds from the start of the turn to each stage.

## A spoken yes
It counts when all of this is true: the question has `tap: false`; the sound of kind `question` was reported as `ended`; nothing else was said in between; `/api/hear` came with the same `device`, and `started_ms_ago` puts the beginning of the speech after that end. Otherwise the question is asked once more, in the new turn. While a question is open, one to three words that are neither yes, no nor a fixed phrase bring "Sorry, yes or no?" in a new turn with a new `confirm`; the second time they count as no. So an app that does not report what it plays can still confirm with the button.
