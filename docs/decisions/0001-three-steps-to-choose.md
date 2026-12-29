# 0001. Phrases, then similarity, then the language model

Date: 2026-12-29

**Situation.** The voice must choose an agent quickly. The language model is good at it, but it is shared with everything else on the server and has no priority: a question was seen waiting 112 seconds in the line before it took 6 seconds itself.

**Choice.** Three steps, the first that is certain wins. (1) Fixed phrases from the registry. (2) The request as a vector (bge-small-en-v1.5, MIT, 34 MB, on the CPU), compared with the example sentences; the best agent is taken when it leads by 0.04 and the sentence shows no sign of a second wish or of leaning on what was said before. (3) The language model, with the five closest agents, a fixed JSON shape and its answer begun for it, so that it does not think first. After two seconds without a first word the voice says that the model is busy, and the turn goes on as background work.

**Measured** on the requests in `evaluation/`: see the README. Three candidates would have lost one of the two agents in 1 of 9 double requests of the tuning half; five lost none.

**Rejected.**
- The model for everything: better understanding, but nothing works while the server is busy.
- A small decision model on the CPU (Laya, tested in research note 9): 19 of 55 right, 0.7 seconds.
- A small general model on the CPU as the way out while the big one is busy. Measured on the harder requests of the tuning half, 4 threads on a busy server: Qwen3.5-2B 17 of 31 right in 4.5 seconds; gemma-4-E2B 19 of 25 right in 3.6 seconds, with 5 GB of memory. Both pick agents fairly well, but give nearly every request that nobody can do ("send a message to my mother") to some agent. Worth another look if the line stays full; the cheaper cure is to keep one place of the model's server free.
- Taking the closest agent when the model is late: on the tuning half this was wrong once in four times at best.
- Letting similarity decide everything: it cannot see "and", "not" or "the other one".
- `reasoning_effort: low`: 239 tokens for one decision, against 20 to 45 when the answer is begun for the model. It stays as the way for models whose prompt format is not known.

**Cost.** onnxruntime and tokenizers are needed for step 2 (optional: without them steps 1 and 3 remain). Every agent needs at least eight example sentences, and missed sentences have to be added by hand; the log says how each request was decided.
