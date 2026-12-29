# Orchestrator

One voice for a home server. You speak, it asks the right programs on the server, several at once when needed, and speaks one answer.

```
$ python3 -m orchestrator ask "how hot is the graphics card and what is waiting for me"
  [Server] Looking at the server
  [Your day] Reading your list
The graphics card is at 86 degrees, which is warm, and 92 percent busy.
17 things waiting for you. The first 3: Reset the login; Change the password; Record a voice note.
```

**Status:** first version, tested on one server. An app and a room device use it over [HTTP](docs/http.md). Everything runs on your own machine: speech and the small model that chooses agents on the CPU, the language model wherever you have it.

## What it does

- **Fixed phrases, then similarity, then the language model.** "How is the night shift doing" needs no model at all. The model is asked only when the first two are not certain, and when it is busy you are told after two seconds and get the answer later.
- **Several agents for one sentence**, at the same time, or one after the other when one needs the result of another. One that fails says so and does not spoil the rest.
- **It asks before it acts.** Anything serious needs a tap on the screen, not a word: a television can speak too. An action is begun once or not at all, also when the power fails in the middle.
- **Slow work goes on in the background** and is reported when it is done. "How far is it?", "stop the job", "quiet" and "more" always work.
- **It speaks while it still writes**, two sentences for each answer, and the rest when you say "more".
- **It remembers** what was said in this talk, and short facts you ask it to keep, in `facts.md` in its data folder, which you can read and edit.

## How fast, how good

MEASURED

## Run it

Needs Python 3.12, a speech service with the interface of `cpu-voice` on port 9961 (`POST /transcribe`, `POST /speak`) and, for free questions, llama.cpp's server on port 9931.

```bash
git clone https://github.com/Parzon/orchestrator && cd orchestrator
cp settings.example.toml settings.toml          # name your paths
uv sync --extra meaning                         # the small model's libraries; without them phrases and the big model remain
PYTHONPATH=src .venv/bin/python -m orchestrator check
PYTHONPATH=src .venv/bin/python -m orchestrator serve
```

The small model that chooses agents is [bge-small-en-v1.5](https://huggingface.co/BAAI/bge-small-en-v1.5) as ONNX (`model_quantized.onnx` and `tokenizer.json`, 34 MB) in the folder named in the settings. The service listens on 127.0.0.1 only; from the phone use `tailscale serve`. As a service: [docs/orchestrator.service](docs/orchestrator.service).

**Add an agent:** any program that reads one line of JSON and prints lines of JSON, and an entry in `agents.toml`. See [docs/agents.md](docs/agents.md). Six small ones are included: the server, your day, ideas, projects, the night shift of coding queues, and memory.

## How it is built

[docs/architecture.md](docs/architecture.md) shows the system at four zoom levels; [docs/decisions/](docs/decisions/) says why the model is asked last, why agents are programs, why nothing is sent twice, what counts as a yes, and why answers are joined by code.

## Limits

- One owner. Everybody who can reach the port is the owner; keep it on localhost or in a private network.
- English, with the Hindi words that slip into Indian English. The examples and the similarity model are English.
- Answers of several agents follow each other. Nobody draws a conclusion across them.
- Whether a request is understood depends on the examples in `agents.toml`. The log says how each was decided; add the sentences it missed.
- When the language model's server is busy with other work, free questions wait in its line. Nothing here can push past it.

## Checks

```bash
./check      # style, types, architecture page and tests; needs uv
```

## Licence

MIT. Used at run time and not included: onnxruntime (MIT), tokenizers (Apache-2.0), bge-small-en-v1.5 (MIT), ffmpeg for `?as=opus`.
