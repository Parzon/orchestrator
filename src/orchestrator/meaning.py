"""Turn a sentence into a vector with a small model on the CPU, so that sentences that mean the same are close.

The model is bge-small-en-v1.5 (MIT), a file of 34 MB. onnxruntime and tokenizers are optional: without them, or without
the file, the voice works with fixed phrases and the language model alone.
"""

import math
from collections.abc import Sequence
from pathlib import Path

THREADS = 2
MOST_TOKENS = 128

type Vector = tuple[float, ...]


class MeaningError(Exception):
    """The model cannot be used. str() says why."""


class Meaning:
    """The model in `folder` (model_quantized.onnx and tokenizer.json). Raises MeaningError when it cannot load."""

    def __init__(self, folder: Path) -> None:
        try:
            import onnxruntime  # noqa: PLC0415  optional
            import tokenizers  # noqa: PLC0415  optional

            tokenizer = tokenizers.Tokenizer.from_file(folder / "tokenizer.json")
            tokenizer.truncation = tokenizers.Truncation(max_length=MOST_TOKENS)
            tokenizer.padding = tokenizers.Padding()
            self._tokenizer = tokenizer.compile()
            options = onnxruntime.SessionOptions()
            options.intra_op_num_threads = THREADS
            self._session = onnxruntime.InferenceSession(
                str(folder / "model_quantized.onnx"), options, providers=["CPUExecutionProvider"]
            )
        except ImportError as error:
            raise MeaningError(f"{error.name} is not installed") from error
        except Exception as error:  # noqa: BLE001  both libraries raise plain Exception for a missing or broken file
            raise MeaningError(f"no usable model in {folder}: {error}") from error
        self._inputs = {each.name for each in self._session.get_inputs()}

    def __call__(self, sentences: Sequence[str]) -> list[Vector]:
        """One vector of length 1 for each sentence."""
        import numpy  # noqa: PLC0415  comes with onnxruntime

        encoded = self._tokenizer.encode_batch(list(sentences), encode_special_tokens=True)
        mask = numpy.array([each.attention_mask for each in encoded], dtype=numpy.int64)
        inputs = {
            "input_ids": numpy.array([each.ids for each in encoded], dtype=numpy.int64),
            "attention_mask": mask,
            "token_type_ids": numpy.zeros_like(mask),
        }
        tokens = self._session.run(None, {name: inputs[name] for name in self._inputs})[0]
        vectors = tokens[:, 0]  # this model puts the meaning into the first token
        vectors = vectors / numpy.linalg.norm(vectors, axis=1, keepdims=True)
        return [tuple(map(float, vector)) for vector in vectors]


def closeness(first: Vector, second: Vector) -> float:
    """The cosine of two vectors of length 1: 1.0 means the same direction."""
    return math.sumprod(first, second)
