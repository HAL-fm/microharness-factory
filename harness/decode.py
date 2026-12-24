"""Reading what a small model actually wrote, and cutting what it repeats.

A 1.7B-class model asked for tool arguments rarely returns JSON. It returns a fenced block, a
trailing comma, single quotes, Python's ``True``, or the object wrapped in a sentence. The wire
parser used to answer ``{"_raw": …}`` to all of it, so a decode that was one character away from
working became a tool call that failed for a reason the model could not see and could not fix.

This module is the ladder between the two, and it is deliberately narrow: every rung is safe to
apply to a *tool-argument object* and unsafe to apply to arbitrary text, so nothing here parses
anything else. Each rung is reported, so a caller can tell "it parsed" from "it parsed after three
guesses" — the difference between a model that is working and one that is being carried.

``cut_repetition`` is the other half. When a model loses its thread it repeats a sentence or a
paragraph until the token budget ends, and the repetition carries no information. Cutting it at
the first repeat keeps the answer and drops the runaway.
"""

import json
import re

_FENCE = re.compile(r"```[a-zA-Z]*\s*\n?(.*?)```", re.S)
_ENVELOPE = re.compile(r"(\{.*\}|\[.*\])", re.S)
_TRAILING = re.compile(r",(\s*[}\]])")
_LITERALS = (("True", "true"), ("False", "false"), ("None", "null"))


def _unfenced(text):
    found = _FENCE.search(text)
    return found.group(1).strip() if found else text


def _enveloped(text):
    found = _ENVELOPE.search(text)
    return found.group(1).strip() if found else text


def _no_trailing_commas(text):
    return _TRAILING.sub(r"\1", text)


def _double_quoted(text):
    """Only when the text holds no double quote at all: then every quote is a delimiter."""
    if "'" in text and '"' not in text:
        return text.replace("'", '"')
    return text


def _python_literals(text):
    for written, js in _LITERALS:
        text = re.sub(r"\b%s\b" % written, js, text)
    return text


_LADDER = (
    ("as written", lambda text: text),
    ("unfenced", _unfenced),
    ("envelope cut", _enveloped),
    ("trailing commas", _no_trailing_commas),
    ("single quotes", _double_quoted),
    ("python literals", _python_literals),
)


def repair_arguments(text):
    """Return ``(arguments, repair)`` for one tool call's raw arguments.

    ``repair`` is ``""`` when the text parsed as it arrived, the rung's name when one was needed,
    and ``"unreadable"`` when nothing worked — in which case the arguments stay ``{"_raw": text}``,
    the shape callers already handle, so a failed decode is still a failed tool call and never a
    silent empty one.
    """
    if isinstance(text, dict):
        return text, ""
    if text is None or (isinstance(text, str) and not text.strip()):
        return {}, ""
    if not isinstance(text, str):
        return {"_raw": text}, "unreadable"
    working = text
    for name, rung in _LADDER:
        working = rung(working)
        try:
            value = json.loads(working)
        except ValueError:
            continue
        if isinstance(value, dict):
            return value, ("" if name == "as written" else name)
    return {"_raw": text}, "unreadable"


_PROSE = re.compile(r"[A-Za-z]")


def _looks_like_prose(piece):
    """A period worth cutting is a sentence, not a glyph run or a data row.

    This is what keeps the cut from corrupting output: a dashed rule, a line of underscores, a hex
    blob and a repeated CSV row all repeat perfectly, and none of them is a model losing its
    thread. Prose has letters and spaces; those have one or neither.
    """
    return bool(_PROSE.search(piece)) and " " in piece


def cut_repetition(text, repeats=3, least=200, least_period=16):
    """Cut a runaway tail at its first copy.

    Finds the smallest repeating suffix that occurs at least ``repeats`` times back to back and
    returns the text up to and including the first of that run. Anything shorter than ``least``
    characters is returned untouched: a three-word answer legitimately repeats a word, and this is
    for a model that lost the thread, not for ordinary prose.

    Only a period that ``_looks_like_prose`` is cut, so tool output that happens to repeat — a
    table rule, a base64 run, a fixture with identical rows — survives intact.
    """
    if not isinstance(text, str) or len(text) < least:
        return text
    end = len(text)
    for size in range(least_period, end // repeats + 1):
        piece = text[end - size:]
        if not _looks_like_prose(piece):
            continue
        run = 0
        start = end - size
        while start >= 0 and text[start:start + size] == piece:
            run += 1
            start -= size
        if run >= repeats:
            return text[:end - size * (run - 1)].rstrip()
    return text
