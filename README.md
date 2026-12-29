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

Measured on 29 December 2026 on one server (24 cores, one GPU) while ten other builders kept it busy: load average 25 to 50, and never a free place at the language model.

**Choosing the right agent.** 133 spoken-style requests with ten agents to choose from: Indian English, half sentences, corrections, two wishes in one sentence, things nobody can do, a television. They were written together with the examples by the same author, so expect less in real use. Everything was tuned on one half; this is the other one, 66 requests:

| Way of choosing | Decides | Right |
|---|---|---|
| Fixed phrases alone | 8 | 8 |
| Similarity alone, when it is clear | 26 | 25 |
| Phrases, then similarity (no language model) | 28 | 27 |
| The closest example, always | 66 | 46 |
| The language model alone | 66 | 61 |
| **All three, as built** | **66** | **61** |

So the first two steps save the model for 28 of 66 requests and cost nothing in quality. Of the five mistakes four asked a wrong agent and one forgot the second of two. No question back was needless. The tuning half: 63 of 65.

**From the end of speech to the first sound**, with real speech sent to the service (`evaluation/speed.py`). "Answer" is the first sound that is not "One moment":

| | no delay | 50 ms delay | 150 ms delay |
|---|---|---|---|
| Fixed phrase | 1.4 s | 1.6 s | 1.4 s |
| Similarity | 1.6 s | 1.3 s | 1.5 s |
| Two agents, no model | 1.3 s | 1.1 s | 1.7 s |
| With the language model, in a full line | 38 to 41 s | 20 s | 31 to 37 s |

Medians of 2 to 16 tries, with a load average around 45; how busy the machine is matters more than the link. The delay is added by waiting, losses were not measured. The first sound of any kind comes after 0.7 to 1.3 s. Earlier the same day, at a load around 25, a fixed phrase took 0.6 to 0.9 s.

Of that, hearing takes 0.15 to 0.5 s, choosing 5 ms, the agent 0.1 to 0.25 s, and making the first sound 0.5 to 0.85 s: speech on a busy processor is most of it. A sentence that was spoken before is there at once: 0.12 to 0.35 s in all.

**When the language model is needed** its own work takes 1.5 s (median), because its answer is begun for it and it does not think first. That day it had to stand in line for 24 to 33 s before. After two seconds the voice says so, and the answer comes later.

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
