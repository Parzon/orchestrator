"""Cut an answer into sentences while it is being written, and make a sentence fit to be spoken."""

import re

_ENDS = re.compile(r"[.!?।…]+[\"')\]]*(?=\s)|\n+")
_NOT_AN_END = re.compile(
    r"(?:\b(?:mr|mrs|ms|dr|prof|st|vs|no|approx|e\.g|i\.e|etc|rs|jan|feb|mar|apr|jun|jul|aug|sep|sept|oct|nov|dec)"
    r"|\b[a-z])\.$",
    re.IGNORECASE,
)
_LINK = re.compile(r"\[([^\]]*)\]\([^)]*\)")
_ADDRESS = re.compile(r"https?://(?:www\.)?([^/\s)]+)\S*")
_MARKS = re.compile(r"[*_`~|<>#]+|^\s*[-+•]\s+", re.MULTILINE)
_FIRST_CLAUSE = re.compile(r"\s*[^.!?।\n]{20,80}?[,;:](?=\s)")
MOST_SENTENCE = 400


class SentenceCutter:
    """Takes pieces of text, gives back sentences as soon as they are complete.

    The very first piece may be a part of a sentence, up to a comma: it is the only sound the owner waits for.
    """

    def __init__(self) -> None:
        self._open = ""
        self._is_first = True

    def feed(self, piece: str) -> list[str]:
        """The sentences that `piece` completes. A sentence is complete when white space follows its end mark."""
        self._open += piece
        done: list[str] = []
        start = 0
        clause = _FIRST_CLAUSE.match(self._open) if self._is_first else None
        if clause is not None:
            done.append(clause.group())
            start = clause.end()
        for end in _ENDS.finditer(self._open, start):
            sentence = self._open[start : end.end()]
            if _NOT_AN_END.search(sentence.strip()):
                continue
            done.append(sentence)
            start = end.end()
        self._open = self._open[start:]
        self._is_first = self._is_first and not done
        return [part for sentence in done for part in _parts(sentence)]

    def rest(self) -> list[str]:
        """What is left when the text has ended."""
        left, self._open = self._open, ""
        return _parts(left)


def _parts(sentence: str) -> list[str]:
    """`sentence` without white space around it, in parts of at most MOST_SENTENCE characters; none when empty."""
    words = " ".join(sentence.split())
    parts: list[str] = []
    while len(words) > MOST_SENTENCE:
        cut = words.rfind(" ", 1, MOST_SENTENCE)
        cut = cut if cut > 0 else MOST_SENTENCE
        parts.append(words[:cut])
        words = words[cut:].strip()
    return [*parts, words] if words else parts


def speakable(sentence: str) -> str:
    """`sentence` as it should be read aloud: no Markdown, links by their words, addresses by their site.

    Empty when nothing in it can be spoken.
    """
    text = _ADDRESS.sub(r"\1", _LINK.sub(r"\1", sentence))
    text = " ".join(_MARKS.sub(" ", text).split())
    return text if re.search(r"\w", text) else ""


def all_sentences(text: str) -> list[str]:
    """All sentences of a finished text."""
    cutter = SentenceCutter()
    return [*cutter.feed(text), *cutter.rest()]
