"""A reply as it should sound: markdown turned into sentences to speak.

Every paragraph, heading, list item and table row becomes a sentence of its
own, so the synthesizer pauses where the reader would and no line run-on
grows past its sentence limit. Code is not read out, links read as their
text, and a sentence still too long is broken at its commas or spaces.
Sentences are then gathered into parts small enough for one request each,
in order, so nothing of the reply is left unspoken.
"""

import re

from markdown_it import MarkdownIt
from markdown_it.token import Token

_MAX_SENTENCE_CHARS = 220
_ENDS_SENTENCE = re.compile(r"[.!?…:;]$")
_SENTENCE_BREAK = re.compile(r"(?<=[.!?…])\s+")
# Replies streamed in parts can come glued: "done.Next" reads as one word.
_GLUED_SENTENCE = re.compile(r"(?<=[a-zа-яёіїєґ][.!?…])(?=[A-ZА-ЯЁІЇЄҐ])")
_BLOCK_CLOSE = frozenset({"paragraph_close", "heading_close", "tr_close"})
_CELL_CLOSE = frozenset({"th_close", "td_close"})
_UNSPOKEN_BLOCKS = frozenset({"fence", "code_block"})

_markdown = MarkdownIt("commonmark", {"html": False}).enable(["table", "strikethrough"])


def speech_parts(markdown: str, max_bytes: int) -> list[str]:
    """The reply as sentences, gathered into parts of at most `max_bytes` UTF-8."""
    parts: list[str] = []
    current = ""
    for sentence in _sentences(markdown):
        joined = f"{current} {sentence}" if current else sentence
        if current and len(joined.encode()) > max_bytes:
            parts.append(current)
            joined = sentence
        current = joined
    return [*parts, current] if current else parts


def _sentences(markdown: str) -> list[str]:
    sentences: list[str] = []
    for block in _blocks(_markdown.parse(markdown)):
        for sentence in _SENTENCE_BREAK.split(block):
            sentences += _within_limit(sentence.strip())
    return [_ended(sentence) for sentence in sentences if sentence]


def _blocks(tokens: list[Token]) -> list[str]:
    blocks: list[str] = []
    parts: list[str] = []
    for token in tokens:
        if token.type in _UNSPOKEN_BLOCKS:
            continue
        if token.type == "inline":
            parts.append(_GLUED_SENTENCE.sub(" ", _inline(token.children or [])))
        elif token.type in _CELL_CLOSE:
            parts.append(", ")
        elif token.type in _BLOCK_CLOSE:
            blocks.append("".join(parts).strip(" ,"))
            parts = []
    return [block for block in blocks if block]


def _inline(children: list[Token]) -> str:
    out: list[str] = []
    for token in children:
        if token.type in {"text", "code_inline"}:
            out.append(token.content)
        elif token.type in {"softbreak", "hardbreak"}:
            out.append(". ")
        elif token.type == "image":
            out.append(token.content or "")
    return "".join(out)


def _within_limit(sentence: str) -> list[str]:
    pieces: list[str] = []
    while len(sentence) > _MAX_SENTENCE_CHARS:
        head = sentence[:_MAX_SENTENCE_CHARS]
        cut = max(head.rfind(", "), head.rfind(" "))
        cut = cut if cut > 0 else _MAX_SENTENCE_CHARS
        pieces.append(sentence[:cut].rstrip(" ,"))
        sentence = sentence[cut:].lstrip(" ,")
    return [*pieces, sentence]


def _ended(sentence: str) -> str:
    return sentence if _ENDS_SENTENCE.search(sentence) else f"{sentence}."
