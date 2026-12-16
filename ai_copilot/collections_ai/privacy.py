"""Keep row identifiers out of external LLM calls.

Identifiers are swapped for per-conversation references (ACCOUNT_REF_1) and restored locally.
Campaign ids are not personal and pass through.
"""
from __future__ import annotations

import re
import csv
from functools import lru_cache
from typing import Any

from . import config

_KINDS = {"ACC": "ACCOUNT", "BRW": "BORROWER", "PAYMENT": "PAYMENT", "AGT": "AGENT", "CALL": "CALL",
          "TGT": "TARGET", "VISIT": "VISIT", "PTP": "PTP", "TXN": "TXN"}
# Optional SYN- prefix: identifiers in the synthetic demo package are redacted the same way.
_IDENTIFIER = re.compile(rf"\b(?:SYN-)?({'|'.join(_KINDS)})-?\d{{5,}}\b", re.IGNORECASE)
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
_PHONE = re.compile(r"(?<!\d)(?:\+?91[-\s]?)?[6-9]\d{9}(?!\d)")
_WORD = re.compile(r"\b[\w'-]+\b", re.UNICODE)


@lru_cache(maxsize=1)
def _private_names() -> frozenset[str]:
    """Known local names stay local. Nothing in this lexicon is logged or exported."""
    names = set()
    for file, column in (("borrowers.csv", "name"), ("agents.csv", "agent_name")):
        path = config.RELEASE_DIR / "raw_snapshot" / file
        if path.exists():
            with path.open(encoding="utf-8-sig", newline="") as handle:
                for row in csv.DictReader(handle):
                    name = " ".join(_WORD.findall(row.get(column, "").casefold()))
                    if name:
                        names.add(name)
    return frozenset(names)


@lru_cache(maxsize=2)
def _name_lengths(names: frozenset[str]) -> tuple[int, ...]:
    return tuple(sorted({len(name.split()) for name in names}, reverse=True))


def _hide_names(text: str) -> str:
    names = _private_names()
    lengths = _name_lengths(names)
    words = list(_WORD.finditer(text))
    parts, cursor, index = [], 0, 0
    while index < len(words):
        found = next((n for n in lengths if index + n <= len(words)
                      and " ".join(w.group().casefold() for w in words[index:index + n]) in names), 0)
        if found:
            parts.extend((text[cursor:words[index].start()], "[name removed]"))
            cursor = words[index + found - 1].end()
            index += found
        else:
            index += 1
    return "".join(parts) + text[cursor:]


class Pseudonymiser:
    def __init__(self) -> None:
        self._forward: dict[str, str] = {}
        self._back: dict[str, str] = {}

    def hide(self, text: str) -> str:
        def swap(match: re.Match[str]) -> str:
            real = match.group(0).upper()
            if real not in self._forward:
                alias = f"{_KINDS[match.group(1).upper()]}_REF_{len(self._forward) + 1}"
                self._forward[real], self._back[alias] = alias, real
            return self._forward[real]

        text = _EMAIL.sub("[email removed]", text)
        text = _PHONE.sub("[phone removed]", text)
        return _hide_names(_IDENTIFIER.sub(swap, text))

    def hide_payload(self, value: Any) -> Any:
        """Redact strings without treating numeric business aggregates as phone text."""
        if isinstance(value, str):
            return self.hide(value)
        if isinstance(value, dict):
            return {self.hide(str(k)): self.hide_payload(v) for k, v in value.items()}
        if isinstance(value, (list, tuple)):
            return [self.hide_payload(v) for v in value]
        return value

    def restore(self, text: str) -> str:
        for alias in sorted(self._back, key=len, reverse=True):
            text = text.replace(alias, self._back[alias])
        return text


def contains_identifier(text: str) -> bool:
    return bool(_IDENTIFIER.search(text) or _EMAIL.search(text) or _PHONE.search(text))
