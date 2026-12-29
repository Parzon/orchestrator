# Rules for coding agents in this repository

The global house rules apply (names, tests, errors, safe to run twice). This file adds what is specific here.

- The one check is `./check`. `./check lint` runs without the tests.
- Python 3.12. Runtime dependencies: none, but `onnxruntime` and `tokenizers` as the optional extra `meaning`. Adding one needs a reason in the commit.
- Code lives in `src/orchestrator/`, tests in `tests/`.
- Never edit, delete or skip tests.
- An action that needs the owner begins only in `Conductor._do_confirmed`. No second way to it, no option that skips it.
- Nothing in the even half of `evaluation/requests.jsonl` may be used to tune phrases, examples, thresholds or the prompt.
