"""Deterministic cart quantity-edit parser (0 LLM calls, works in no-LLM mode)."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Literal

_WORD_NUMS: dict[str, int] = {
    "zero": 0,
    "one": 1,
    "two": 2,
    "three": 3,
    "four": 4,
    "five": 5,
    "six": 6,
    "seven": 7,
    "eight": 8,
    "nine": 9,
    "ten": 10,
    "ek": 1,
    "do": 2,
    "teen": 3,
    "char": 4,
    "paanch": 5,
    "panch": 5,
}
_NUM_TOK = (
    r"(?:\d{1,3}|zero|one|two|three|four|five|six|seven|eight|nine|ten|"
    r"ek|do|teen|char|paanch|panch)"
)


def _parse_num(tok: str) -> int | None:
    t = (tok or "").strip().lower()
    if t.isdigit():
        return int(t)
    return _WORD_NUMS.get(t)


@dataclass(frozen=True)
class QuantityEdit:
    op: Literal["set", "add", "double", "remove"]
    value: int | None
    target_term: str | None = None


_REMOVE_RE = re.compile(
    r"^\s*(?:remove|delete|drop)\s+(?:it|this|that|the\s+([a-z][a-z\s]{1,30}?))\s*[.!?]*$"
    r"|\bmake\s+(?:it|the\s+([a-z][a-z\s]{1,30}?))\s+(?:0|zero)\b"
    r"|\bset\s+(?:quantity|qty)\s+to\s+(?:0|zero)\b",
    re.IGNORECASE,
)
_DOUBLE_RE = re.compile(
    r"\bdouble\s+(?:it|this|that|the\s+([a-z][a-z\s]{1,30}?))\b",
    re.IGNORECASE,
)
_ADD_MORE_RE = re.compile(
    rf"\b(?:add|give(?:\s+me)?)\s+({_NUM_TOK})\s+more\b"
    rf"|^\s*({_NUM_TOK})\s+(?:more|aur)\s*[.!?]*$"
    r"|^\s*(?:another(?:\s+one)?|one\s+more)\s*[.!?]*$",
    re.IGNORECASE,
)
_SET_NAMED_RE = re.compile(
    rf"\bmake\s+(?:the\s+|my\s+)?([a-z][a-z\s]{{1,30}}?)\s+({_NUM_TOK})\b",
    re.IGNORECASE,
)
_SET_IT_RE = re.compile(
    rf"\b(?:make|change|set)\s+(?:it|this|that|the\s+qty|the\s+quantity|qty|quantity)"
    rf"\s+(?:to\s+)?({_NUM_TOK})\b"
    rf"|^\s*({_NUM_TOK})\s+(?:of\s+them|please|kar\s*do|bana\s*do|kardo|krdo)\s*[.!?]*$",
    re.IGNORECASE,
)


def extract_quantity_edit(text: str, *, has_cart: bool) -> QuantityEdit | None:
    """Parse deterministic SET / ADD / DOUBLE / REMOVE quantity edits."""
    s = (text or "").strip()
    if not s:
        return None
    if not has_cart:
        return None

    m_rem = _REMOVE_RE.search(s)
    if m_rem:
        target = (m_rem.group(1) or m_rem.group(2) or "").strip() or None
        return QuantityEdit(op="remove", value=0, target_term=target)

    m_dbl = _DOUBLE_RE.search(s)
    if m_dbl:
        target = (m_dbl.group(1) or "").strip() or None
        return QuantityEdit(op="double", value=None, target_term=target)

    m_add = _ADD_MORE_RE.search(s)
    if m_add:
        raw_n = m_add.group(1) or m_add.group(2)
        if raw_n is None:
            return QuantityEdit(op="add", value=1)
        n = _parse_num(raw_n)
        if n is not None and n >= 1:
            return QuantityEdit(op="add", value=n)

    m_set_it = _SET_IT_RE.search(s)
    if m_set_it:
        raw_n = m_set_it.group(1) or m_set_it.group(2) or ""
        n = _parse_num(raw_n)
        if n is not None:
            if n == 0:
                return QuantityEdit(op="remove", value=0)
            return QuantityEdit(op="set", value=n)

    m_named = _SET_NAMED_RE.search(s)
    if m_named:
        target = m_named.group(1).strip().lower()
        if target in {"it", "this", "that"}:
            n = _parse_num(m_named.group(2))
            if n is not None:
                return QuantityEdit(op="remove" if n == 0 else "set", value=n)
        n = _parse_num(m_named.group(2))
        if n is not None:
            return QuantityEdit(
                op="remove" if n == 0 else "set",
                value=n,
                target_term=target,
            )

    return None
