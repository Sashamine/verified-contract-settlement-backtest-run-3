"""Numbered sentences and passages.

A reader points at text by number instead of copying it. Two readers agree on a passage when their
ranges overlap enough, which a program can check without judging wording. A wrong number cannot be
detected here; it shows up as disagreement, or as "not about this" when the passage is put back in
front of the readers.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Iterable

# A sentence may end at . ? ! (with any closing quote or bracket, and a footnote number stuck to it)
# before a capital, a quote or a bracket ("4.1 The" is a section number, not an end); a clause of a list may end at ; before "(". The cut is
# mechanical.
_CLOSE = r"[\"”’')\]]*"
_END = re.compile(r"(?:(?:(?<![0-9])[.?!]" + _CLOSE + r"[0-9]{0,3}|[.?!]" + _CLOSE + r")\s+(?=[A-Z\"“(\[]))|(?:;\s+(?=\())")
_LAST_WORD = re.compile(r"([A-Za-z][A-Za-z.&]*)[.?!]" + _CLOSE + r"[0-9]{0,3}\s+$")
ABBREVIATIONS = frozenset(
    "inc corp co ltd llc lp l.p no nos v vs del ch ex exs compl dkt id sec secs art u.s e.g i.e mr ms mrs dr jr sr st cf "
    "op tr cir supp super a.2d a.3d jan feb mar apr jun jul aug sep sept oct nov dec approx est al ob ab rb am defs pls br".split()
)


def sentences(block: str) -> list[str]:
    """Cut one paragraph into sentences. A full stop after a listed abbreviation or a single letter
    ("Inc.", "v.", "A.") is not an end. A wrong cut only makes a unit shorter or longer."""
    out, start = [], 0
    for match in _END.finditer(block):
        word = _LAST_WORD.search(block[start:match.end()])
        if word and (word.group(1).lower().rstrip(".") in ABBREVIATIONS or len(word.group(1)) == 1):
            continue
        out.append(block[start:match.end()].strip())
        start = match.end()
    out.append(block[start:].strip())
    return [s for s in out if s]


SHORT_PIECE = 25    # a shorter piece (a heading, a footnote or page number) is joined to the piece after it
LONG_PIECE = 800    # a longer piece (a list written as one sentence) is cut at its semicolons


def pieces(text: str) -> list[str]:
    """Cut a text into the pieces readers point at: the sentences of each paragraph (paragraphs
    being separated by blank lines, and the lines inside one joined first, so a piece does not
    depend on where a PDF broke a line); then a very long piece is cut at its semicolons, and a very
    short one is joined to the piece that follows it. Nothing is dropped."""
    cut: list[str] = []
    for block in re.split(r"\n\s*\n", text.replace("\x0c", "\n\n")):
        joined = " ".join(line.strip() for line in block.splitlines() if line.strip())
        for sentence in sentences(joined):
            cut += [part.strip() for part in re.split(r"(?<=;)\s+", sentence)] if len(sentence) > LONG_PIECE else [sentence]
    out: list[str] = []
    carry = ""
    for piece in cut:
        piece = f"{carry} {piece}".strip()
        if len(piece) < SHORT_PIECE:
            carry = piece
        else:
            out.append(piece)
            carry = ""
    if carry:
        if out:
            out[-1] = f"{out[-1]} {carry}"
        else:
            out.append(carry)
    return out


@dataclass(frozen=True)
class Doc:
    """A text cut into numbered pieces (see `pieces`)."""
    lines: tuple[str, ...]

    @classmethod
    def of(cls, text: str) -> "Doc":
        return cls(tuple(pieces(text)))

    def __len__(self) -> int:
        return len(self.lines)

    def render(self) -> str:
        return "\n".join(f"[{i}] {line}" for i, line in enumerate(self.lines, start=1))

    def excerpt(self, span: tuple[int, int]) -> str:
        return "\n".join(f"[{i}] {self.lines[i - 1]}" for i in range(span[0], span[1] + 1))


def _whole(value: Any) -> int | None:
    if type(value) is int:
        return value
    if isinstance(value, str) and value.strip().isdigit():
        return int(value.strip())
    return None


def check_spans(value: Any, doc: Doc, most: int, longest: int) -> tuple[list[tuple[int, int]], list[str], list[str]]:
    """Passages a reader gave as [{"from": 3, "to": 5}, ...], in the reader's order.
    Returns (passages, problems, notes). A passage that is not a range of numbers inside the text is
    a problem: the caller treats the whole answer as unusable, because the reader may have been
    pointing somewhere else. A passage longer than `longest` is cut to its first `longest` pieces,
    and passages beyond the first `most` are left out; each is noted and counted, not hidden."""
    if not isinstance(value, list):
        return [], ["passages must be a list"], []
    spans: list[tuple[int, int]] = []
    problems: list[str] = []
    notes: list[str] = []
    for item in value:
        start, end = (_whole(item.get("from")), _whole(item.get("to"))) if isinstance(item, dict) else (None, None)
        if start is None or end is None or not 1 <= start <= end <= len(doc):
            problems.append(f"passage {item!r} is not a range of numbers in the text")
            continue
        if end - start + 1 > longest:
            notes.append(f"clipped: passage {start}-{end} is longer than {longest}; its first {longest} pieces are used")
            end = start + longest - 1
        if (start, end) in spans:
            continue
        if len(spans) >= most:
            notes.append(f"clipped: more than {most} passages; {start}-{end} left out")
        else:
            spans.append((start, end))
    return spans, problems, notes


@dataclass(frozen=True)
class Group:
    """Passages from different readers that point at the same text."""
    span: tuple[int, int]
    readers: tuple[str, ...]


def same_text(a: tuple[int, int], b: tuple[int, int]) -> bool:
    """Two passages point at the same text when they share at least half the units of the shorter
    one. Touching at one end of two long passages is not enough."""
    both = min(a[1], b[1]) - max(a[0], b[0]) + 1
    shorter = min(a[1] - a[0], b[1] - b[0]) + 1
    return both >= 1 and 2 * both >= shorter


def groups(spans_by_reader: dict[str, Iterable[tuple[int, int]]], longest: int) -> list[Group]:
    """Group passages in text order. A passage joins a group only if it points at the same text as
    EVERY passage already in it, comes from a reader not yet in it, and leaves the group no longer
    than `longest`. So a chain of passages that each overlap the next does not become one group."""
    items = sorted({(span, reader) for reader, spans in spans_by_reader.items() for span in spans})
    built: list[list[tuple[tuple[int, int], str]]] = []
    for span, reader in items:
        for members in built:
            low = min(span[0], *(m[0][0] for m in members))
            high = max(span[1], *(m[0][1] for m in members))
            if (reader not in {m[1] for m in members} and high - low + 1 <= longest
                    and all(same_text(span, m[0]) for m in members)):
                members.append((span, reader))
                break
        else:
            built.append([(span, reader)])
    return [Group((min(m[0][0] for m in g), max(m[0][1] for m in g)), tuple(sorted(m[1] for m in g))) for g in built]


__all__ = ["ABBREVIATIONS", "Doc", "Group", "check_spans", "groups", "pieces", "same_text", "sentences"]
