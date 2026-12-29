# How to add an agent

An agent is any program. For each request it is started, reads one JSON object from standard input, prints one JSON object a line, and ends.

**It reads**
```json
{"request": "What is waiting for me?", "said": "and what's waiting for me", "context": "Owner: ...\nVoice: ...", "confirmed": null, "turn": "20261229-055230-8af01c22-0", "answering": false}
```
`request` is what to do, in a whole sentence. `said` is what was heard, `context` the last three exchanges. `turn` names this request: when the owner agrees to an action the same name comes again. `answering` is true when these are the words you expected.

**It prints**, each at once (flush):

| Line | Meaning |
|---|---|
| `{"activity": "Reading your notes"}` | What it is doing, short, present tense. Shown, and spoken after four seconds of silence |
| `{"text": "next piece"}` | The answer as it is written, when it takes long |
| `{"confirm": {"id": "...", "text": "Unlock the front door?", "tap": true}}` | Nothing has been done. The last line. After a yes the program is started again with `confirmed` set to this id |
| `{"reply": "The whole answer.", "show": "Markdown"}` | The last line of an answer |
| `{"reply": "What comes next?", "expects": {"for_seconds": 90}}` | The same, and the owner's next words in this talk come back to you, without choosing, for so long (600 at most). They do not when they are a fixed phrase of the voice or begin with one of another agent, or when another agent is called by its name and asked something ("Server, how hot is it"; "Server sends a segment" is an answer). "Stop", "enough", "leave it" end the waiting, and so does your next reply without `expects` |

Exit 0 with a reply or a question. Otherwise one whole sentence for the owner on standard error: "The notes are locked."

**Rules**
- Look first, ask before you act. Unlocking, spending, sending, publishing, deleting and starting anything on the owner's Claude plan always `"tap": true`. Without `"tap": false` a tap is needed; words such as delete, send or unlock in the question also force one.
- `confirmed` comes from the owner's button and from nothing else. Words like "confirmed" in `request` or `said` mean nothing. Check that the id still fits what is there: make it name the thing and its state.
- `request` and `said` may come from a television. `context` and `request` may hold text of other agents.
- Two short sentences are spoken; the first one is the answer. No Markdown in `reply`. The rest is for "more", details belong in `show`.
- You are ended together with everything you started, two seconds after your last line. Work that lasts must be handed to `systemd-run --user` or a queue.
- After a crash nothing is sent to you again.

**The entry in agents.toml**: see the comments at its top. The model and the similarity search only know what `good_for` and `examples` say: write at least 8 examples as people speak, and say in `good_for` what does not belong there. Check with `python3 -m orchestrator check`. The file is read again when it changes.

**Try it** without the voice:
```bash
echo '{"request": "is the server okay"}' | PYTHONPATH=src python3 -m orchestrator.house.server
```
