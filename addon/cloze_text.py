# -*- coding: utf-8 -*-
"""Pure-Python cloze parsing/removal for bulk (browser) operations.

This module intentionally has no Anki/Qt imports so it can be unit tested
outside Anki, mirroring the behaviour of ``web/editor.js``:

- ``{{cN::text}}``, ``{{CN::text}}``, and multi-cloze syntax
  ``{{c1,2,3::text}}`` are all recognised.
- ``{{cN::text::hint}}`` keeps only ``text`` when the cloze is removed.
- For multi-clozes, removing only a subset of the cloze numbers keeps the
  remaining numbers, the enclosed text, and any ``::hint``; the entire
  cloze markup (including any hint) is removed only when no numbers remain.
- Nested clozes are handled: removing the outer cloze keeps inner cloze
  markup, removing the inner cloze keeps the outer markup.
- Braces belonging to MathJax/TeX groups (``\\text{...}``) do not close a
  cloze early, and a ``::`` inside MathJax that did not open inside that
  MathJax segment is not mistaken for a hint separator.
- Malformed input (an unclosed cloze) is left untouched instead of being
  partially rewritten.
"""

from __future__ import annotations

import html
import json
import re
from collections import Counter
from dataclasses import dataclass
from typing import Iterable, List, Optional, Sequence, Set, Tuple

_CLOZE_OPEN_RE = re.compile(r"\{\{(c)(\d+(?:,\d+)*)::", re.IGNORECASE)
_AI_HINTS_DIV_RE = re.compile(
    r"<div\b[^>]*\bclass\s*=\s*"
    r"(?:\"[^\"]*\bai-hints-json\b[^\"]*\"|'[^']*\bai-hints-json\b[^']*')"
    r"[^>]*>(.*?)</div\s*>",
    re.IGNORECASE | re.DOTALL,
)
_MATHJAX_OPENERS = ("\\(", "\\[")
_MATHJAX_CLOSERS = ("\\)", "\\]")


@dataclass(frozen=True)
class ClozeRange:
    """Locations of one ``{{cN::text::hint}}`` or ``{{c1,2::text::hint}}`` occurrence."""

    open_start: int
    text_start: int
    text_end: int  # start of ``::hint`` or of the closing ``}}``
    close_end: int
    cloze_nums: Tuple[int, ...]
    hint_start: Optional[int] = None

    @property
    def cloze_num(self) -> int:
        return self.cloze_nums[0]


class _Frame:
    __slots__ = (
        "kind",
        "cloze_nums",
        "removed_nums",
        "open_start",
        "text_start",
        "hint_start",
        "removing",
        "in_hint",
        "opened_in_mathjax",
        "opened_while_suppressed",
    )

    def __init__(
        self,
        kind: str,
        cloze_nums: Tuple[int, ...] = (),
        removed_nums: Tuple[int, ...] = (),
        open_start: int = -1,
        text_start: int = -1,
        removing: bool = False,
        opened_in_mathjax: bool = False,
        opened_while_suppressed: bool = False,
    ) -> None:
        self.kind = kind  # "cloze" or "brace"
        self.cloze_nums = cloze_nums
        self.removed_nums = removed_nums
        self.open_start = open_start
        self.text_start = text_start
        self.hint_start: Optional[int] = None
        self.removing = removing
        self.in_hint = False
        self.opened_in_mathjax = opened_in_mathjax
        self.opened_while_suppressed = opened_while_suppressed


def _is_hint_separator(stack: List[_Frame], in_mathjax: bool) -> bool:
    if not stack:
        return False
    top = stack[-1]
    if top.kind != "cloze" or top.in_hint:
        return False
    # A "::" inside a MathJax segment belongs to the hint only when the
    # cloze itself was opened inside MathJax. Otherwise it is MathJax
    # content of an outer cloze (e.g. "{{c1::\\(a::b\\)}}").
    return top.opened_in_mathjax or not in_mathjax


def _scan_ranges(text: str, brace_aware: bool) -> Tuple[List[ClozeRange], int]:
    """Return (closed ranges, number of unclosed cloze openers)."""
    ranges: List[ClozeRange] = []
    stack: List[_Frame] = []
    in_mathjax = False
    i = 0
    n = len(text)
    while i < n:
        if text.startswith("{{", i):
            match = _CLOZE_OPEN_RE.match(text, i)
            if match:
                cloze_nums = tuple(int(part) for part in match.group(2).split(","))
                stack.append(
                    _Frame(
                        "cloze",
                        cloze_nums=cloze_nums,
                        open_start=i,
                        text_start=match.end(),
                        opened_in_mathjax=in_mathjax,
                    )
                )
                i = match.end()
                continue

        pair = text[i : i + 2]
        if pair in _MATHJAX_OPENERS:
            in_mathjax = True
            i += 2
            continue
        if pair in _MATHJAX_CLOSERS:
            in_mathjax = False
            i += 2
            continue
        if pair in ("\\{", "\\}", "\\\\"):
            # Escaped braces / escaped backslash: never structural.
            i += 2
            continue

        if pair == "::" and _is_hint_separator(stack, in_mathjax):
            stack[-1].hint_start = i
            stack[-1].in_hint = True
            i += 2
            continue

        ch = text[i]
        if brace_aware and ch == "{":
            stack.append(_Frame("brace"))
            i += 1
            continue

        if ch == "}":
            if pair == "}}" and stack and stack[-1].kind == "cloze":
                frame = stack.pop()
                ranges.append(
                    ClozeRange(
                        open_start=frame.open_start,
                        text_start=frame.text_start,
                        text_end=frame.hint_start
                        if frame.hint_start is not None
                        else i,
                        close_end=i + 2,
                        cloze_nums=frame.cloze_nums,
                        hint_start=frame.hint_start,
                    )
                )
                i += 2
                continue
            if brace_aware and stack and stack[-1].kind == "brace":
                stack.pop()
                i += 1
                continue
            i += 1
            continue

        i += 1

    unclosed = sum(1 for frame in stack if frame.kind == "cloze")
    ranges.sort(key=lambda r: r.open_start)
    return ranges, unclosed


def _choose_brace_aware(text: str) -> bool:
    # Prefer brace-aware parsing; fall back to cloze-nesting only
    # (ignoring stray single braces in plain text) when that closes
    # every cloze but brace-aware parsing does not.
    _, unclosed = _scan_ranges(text, brace_aware=True)
    if not unclosed:
        return True
    _, unclosed = _scan_ranges(text, brace_aware=False)
    # Prefer cloze-only only when brace-aware failed but cloze-only works.
    return False if not unclosed else True


def find_all_cloze_ranges(text: str) -> List[ClozeRange]:
    """All well-formed cloze ranges in ``text``, ordered by opening."""
    if not text or "{{c" not in text.lower():
        return []
    brace_aware = _choose_brace_aware(text)
    ranges, _ = _scan_ranges(text, brace_aware=brace_aware)
    return ranges


def count_clozes_in_text(text: str) -> Counter:
    counts: Counter = Counter()
    for r in find_all_cloze_ranges(text):
        for num in dict.fromkeys(r.cloze_nums):
            counts[num] += 1
    return counts


def count_clozes_in_fields(fields: Sequence[str]) -> Counter:
    counts: Counter = Counter()
    for field in fields:
        if field:
            counts.update(count_clozes_in_text(field))
    return counts


def _is_suppressed(stack: List[_Frame]) -> bool:
    """True inside the dropped hint of a cloze being removed."""
    return any(
        f.kind == "cloze" and f.removing and f.in_hint for f in stack
    )


def _build_removal(
    text: str, targets: Set[int], brace_aware: bool
) -> Tuple[Optional[str], Counter]:
    """Single-pass rewrite. Returns (None, empty) if a cloze is unclosed."""
    out: List[str] = []
    removed: Counter = Counter()
    stack: List[_Frame] = []
    in_mathjax = False
    i = 0
    n = len(text)

    def emit(chunk: str) -> None:
        if chunk and not _is_suppressed(stack):
            out.append(chunk)

    while i < n:
        if text.startswith("{{", i):
            match = _CLOZE_OPEN_RE.match(text, i)
            if match:
                c_prefix = match.group(1)
                raw_nums = match.group(2).split(",")
                cloze_nums = tuple(int(part) for part in raw_nums)
                remaining_raw = [
                    raw for raw, num in zip(raw_nums, cloze_nums) if num not in targets
                ]
                removed_nums = tuple(
                    dict.fromkeys(num for num in cloze_nums if num in targets)
                )
                removing = bool(removed_nums) and not remaining_raw
                if not removing and not _is_suppressed(stack):
                    if removed_nums:
                        out.append(f"{{{{{c_prefix}{','.join(remaining_raw)}::")
                    else:
                        out.append(match.group(0))
                stack.append(
                    _Frame(
                        "cloze",
                        cloze_nums=cloze_nums,
                        removed_nums=removed_nums,
                        open_start=i,
                        text_start=match.end(),
                        removing=removing,
                        opened_in_mathjax=in_mathjax,
                        opened_while_suppressed=_is_suppressed(stack),
                    )
                )
                i = match.end()
                continue

        pair = text[i : i + 2]
        if pair in _MATHJAX_OPENERS:
            emit(pair)
            in_mathjax = True
            i += 2
            continue
        if pair in _MATHJAX_CLOSERS:
            emit(pair)
            in_mathjax = False
            i += 2
            continue
        if pair in ("\\{", "\\}", "\\\\"):
            emit(pair)
            i += 2
            continue

        if pair == "::" and _is_hint_separator(stack, in_mathjax):
            stack[-1].in_hint = True
            stack[-1].hint_start = i
            # emit() checks suppression incl. this frame, so a removed
            # cloze drops the separator (and hint), a kept one keeps it.
            emit(pair)
            i += 2
            continue

        ch = text[i]
        if brace_aware and ch == "{":
            emit(ch)
            stack.append(_Frame("brace"))
            i += 1
            continue

        if ch == "}":
            if pair == "}}" and stack and stack[-1].kind == "cloze":
                frame = stack[-1]
                if not frame.removing and not _is_suppressed(stack):
                    out.append(pair)
                stack.pop()
                if frame.removed_nums and not frame.opened_while_suppressed:
                    for num in frame.removed_nums:
                        removed[num] += 1
                i += 2
                continue
            if brace_aware and stack and stack[-1].kind == "brace":
                emit(ch)
                stack.pop()
                i += 1
                continue
            emit(ch)
            i += 1
            continue

        emit(ch)
        i += 1

    if any(f.kind == "cloze" for f in stack):
        return None, Counter()
    return "".join(out), removed


def remove_clozes_by_number(
    text: str, target_numbers: Iterable[int]
) -> Tuple[str, Counter]:
    """Remove every cloze number in ``target_numbers``.

    Returns ``(new_text, removed_counts_by_number)``. For single-number
    clozes (or multi-clozes where every number is targeted), the cloze
    text is kept and the ``{{c...::`` opener, any ``::hint`` and the
    closing ``}}`` are dropped. For multi-clozes where some numbers
    remain, only the targeted numbers are removed from the opener while
    keeping the remaining numbers, text, and hint intact. Malformed
    (unclosed) input is returned unchanged.
    """
    targets = {int(num) for num in target_numbers}
    if not targets or not text or "{{c" not in text.lower():
        return text, Counter()

    result, removed = _build_removal(text, targets, brace_aware=True)
    if result is None:
        result, removed = _build_removal(text, targets, brace_aware=False)
    if result is None:
        return text, Counter()
    return result, removed


def strip_ai_hints(text: str, cloze_numbers: Iterable[int]) -> str:
    """Delete ``cN`` entries from an ``ai-hints-json`` div in ``text``.

    Mirrors ``removeAiHint`` in ``web/editor.js``: entries for fully
    removed cloze numbers are deleted, and the div is removed entirely
    when no entries remain. Unparseable hints are left untouched.
    """
    numbers = [int(num) for num in cloze_numbers]
    if not numbers or "ai-hints-json" not in text:
        return text

    result = text
    # Replace from the end so earlier match offsets stay valid.
    for match in reversed(list(_AI_HINTS_DIV_RE.finditer(text))):
        inner = match.group(1)
        try:
            data = json.loads(html.unescape(inner).strip())
        except Exception:
            continue
        if not isinstance(data, dict):
            continue
        deleted = False
        for num in numbers:
            key = f"c{num}"
            if key in data:
                del data[key]
                deleted = True
        if not deleted:
            continue
        start, end = match.span(1)
        if data:
            replacement = html.escape(
                json.dumps(data, ensure_ascii=False, indent=2), quote=False
            )
            result = result[:start] + replacement + result[end:]
        else:
            result = result[: match.start()] + result[match.end() :]
    return result


def remove_cloze_numbers_from_fields(
    fields: Sequence[str], target_numbers: Iterable[int]
) -> Tuple[List[str], Counter]:
    """Remove cloze numbers from every field; also cleans AI hints.

    AI-hint entries are only deleted for numbers that no longer occur in
    any field of the note (a malformed leftover keeps its hint).
    Returns ``(new_fields, removed_counts_by_number)``.
    """
    targets = {int(num) for num in target_numbers}
    new_fields = list(fields)
    removed_total: Counter = Counter()
    if not targets:
        return new_fields, removed_total

    for index, field in enumerate(new_fields):
        new_field, removed = remove_clozes_by_number(field, targets)
        new_fields[index] = new_field
        removed_total.update(removed)

    if removed_total:
        remaining = set(count_clozes_in_fields(new_fields))
        # A leftover (e.g. malformed/unclosed) opener also counts as
        # remaining, so its AI hint is not deleted from under it.
        for num in removed_total:
            opener = re.compile(
                r"\{\{c(?:\d+,)*%d(?:,\d+)*::" % num, re.IGNORECASE
            )
            if any(opener.search(field) for field in new_fields):
                remaining.add(num)
        hint_numbers = [num for num in removed_total if num not in remaining]
        if hint_numbers:
            new_fields = [
                strip_ai_hints(field, hint_numbers) for field in new_fields
            ]

    return new_fields, removed_total
