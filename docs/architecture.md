# Architecture

Four zoom levels (the C4 model). Stop reading when you know enough. Every diagram must be true today.

## Level 1: Context
The owner of a home server speaks to one voice. It answers by itself or asks the right programs on the server, and makes one spoken answer of what they say.

```mermaid
flowchart LR
  owner([Owner]) -->|speaks, taps yes or no| app[App on the phone, room device, cockpit]
  app -->|HTTPS inside the private network| voice[Orchestrator]
  voice -->|sound to text, text to sound| speech[cpu-voice]
  voice -->|"who should answer this?"| model[Language model]
  voice -->|a request in words| agents[Agents: one program for each project]
  agents -->|read and act| world[(The server, notes, the house, queues)]
```

What it is not: it has no tools of its own. Without the agents it can tell the time and make conversation.

## Level 2: Containers

```mermaid
flowchart LR
  app[App or device] -->|"HTTP, JSON and WAV, 127.0.0.1:9960"| service["orchestrator serve (Python)"]
  service -->|"HTTP :9961"| speech[cpu-voice serve]
  service -->|"HTTP :9931, only when unsure"| model[llama-server]
  service -->|"starts, JSON lines"| agents["agent programs"]
  service -->|reads, again when changed| registry[("agents.toml")]
  service -->|one JSON file a turn| turns[("data/turns/")]
  service -->|reads| facts[("data/facts.md")]
  agents -->|"the agent memory writes"| facts
```

| Container | Technology | Runs as | Lost if it dies |
|---|---|---|---|
| Service | Python 3.12, standard library; onnxruntime for the small model that chooses | systemd user unit | Sounds in memory (made again when asked for) and the words of an answer that was being written. The turn itself goes on or is reported |
| Turns | JSON files, one folder a day | files | Nothing: each is on disk before it is acted on |
| Facts | Markdown, one line a fact | a file the owner may edit | Nothing |
| Agents | any language, see [agents.md](agents.md) | a process for each request | That one answer |

## Level 3: Components

```mermaid
flowchart TB
  main["__main__"] --> service & client
  service --> server --> web --> conductor
  service --> recovery --> conductor
  web --> guard & pages & views & openai_door
  conductor --> deciding & jobs & consent & ledger & run
  deciding --> quick & own_words
  deciding --> choosing --> decision
  quick --> phrases & similarity
  similarity --> meaning
  jobs --> agents
  consent --> questions
  conductor --> hearing --> questions
  run --> answer & speaker --> sentences
  ledger & consent & run & jobs --> turns --> files
```

| Module | One job | Needs | Pure? |
|---|---|---|---|
| `settings` | Read settings.toml | | yes |
| `registry` | Read agents.toml; a bad entry is left out and named | | yes |
| `phrases` | Recognise fixed phrases | `registry` | yes |
| `meaning` | Sentence to vector, on the CPU | | loads a file |
| `similarity` | Choose by closeness to the examples, or say who comes into question | `meaning`, `phrases` | yes |
| `quick` | Phrase, similarity or parts of a sentence: what is certain without the model | `phrases`, `similarity`, `decision` | yes |
| `decision` | The prompt, the JSON shape, and checking what the model wrote | `registry` | yes |
| `model` | One call to the language model, piece by piece, that can be broken off | | network |
| `choosing` | Do not let the owner wait for a model that is busy | `decision` | a thread |
| `own_words` | The model's own sentences, without claims that something was done | `sentences` | yes |
| `deciding` | At once when it is certain, else by the model; every choice is logged | `quick`, `choosing`, `own_words`, `tools` | no |
| `builtin` | What needs nobody: time, more, quiet, how far is it | `phrases` | yes |
| `agents` | Run one agent program, stop it with everything it started | `registry` | processes |
| `jobs` | Several agents at once; results into later requests; failures stay apart | `agents`, `questions`, `run` | threads |
| `questions` | What counts as a yes; which words always need a tap | `phrases`, `turns` | yes |
| `consent` | Take a question out of a turn, exactly once | `questions`, `ledger` | through `turns` |
| `answer` | One growing text from several speakers | | yes |
| `sentences` | Cut text into sentences; make them speakable | | yes |
| `speaker` | Sentences to sounds, in order; two sentences, then "more" | `sentences`, `voice` | a thread |
| `hearing` | Which short words are likely now, and what was meant when they were heard badly | `questions` | yes |
| `voice` | The speech service | | network |
| `turns` | What a turn is; the only writer of turns | `files` | files |
| `files` | Write a file whole or not at all | | files |
| `ledger` | News, jobs, the talk so far, what was played | `turns` | through `turns` |
| `run` | What is alive only while a turn is being answered | `answer`, `speaker`, `turns` | no |
| `tools` | The outside world as functions, and the manner of the voice | | yes |
| `conductor` | The way of a turn from words to the last sound | nearly all above | no |
| `recovery` | After a crash: finish, or say what was lost | `conductor` | no |
| `guard` | Whether a request may be answered at all | | yes |
| `openai_door` | The same voice in the form of OpenAI's chat API | `conductor` | no |
| `views` | What the outside sees of a turn | `turns` | yes |
| `pages` | The files of the app | | files |
| `web` | Which request gets which answer | `conductor`, `guard`, `views`, `pages` | no |
| `server` | Sockets | `web` | network |
| `service` | Put it all together | all | no |
| `client` | Ask the service from a terminal | | network |
| `__main__` | Command line | `service`, `client` | no |

The first agents are in `house/`. They are programs of their own and share nothing with the service but `phrases` and `files`:

| Module | One job |
|---|---|
| `speaking` | Read the order, print the events |
| `places` | Where they look: folders, one address, two programs |
| `server` | What runs, what failed, temperature, memory, disk |
| `day` | The briefing and what waits for the owner |
| `ideas` | Save an idea, say which are open |
| `projects` | What a project is and how far it is |
| `night_shift` | Progress of the queues; stop or resume one after a tap |
| `memory` | Remember, list and forget facts |

## Level 4: Code

**The way of a turn**

```mermaid
stateDiagram-v2
  [*] --> hearing: a recording
  [*] --> thinking: a text
  hearing --> thinking: transcribed, recording removed
  thinking --> working: agents chosen
  thinking --> done: the voice answers itself
  working --> done
  working --> confirm: an agent asks before it acts
  confirm --> working: yes, once
  confirm --> done: no
  thinking --> failed
  working --> failed
  hearing --> stopped
  thinking --> stopped
  working --> stopped
  confirm --> stopped
```

**Yes, exactly once.** An agent that wants to act ends with a question and has done nothing. The question gets an id that cannot be guessed. `consent` removes it from the turn and writes `doing` in the same file and the same rename; only a turn whose `doing` is that question begins the action, in `Conductor._do_confirmed`. A second tap finds no question. A crash after that point finds `doing`, says "I do not know whether it was done", and never begins again.

**One text from several agents.** One agent has the floor and its words are added at once; the others wait until it has ended, those that are finished first. So the text only grows at its end and its sentences can be spoken while others still work.

## Across all levels
- **Where state lives.** Turns in `turns` only; facts in the agent `memory` only; the registry belongs to the owner.
- **What comes in from outside.** Requests: `guard`, then `web` checks every field. What was heard and what the model writes: `decision` allows only known agents. What agents return is text and is never read as an instruction; it goes into a later request only where the decision put a `{1}`.
- **When the power goes.** What had not reached an agent goes on after the start. Work that had begun is lost and the owner is told so. An action is never repeated. See [decision 3](decisions/0003-nothing-is-sent-twice.md).
