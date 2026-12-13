"""Unit code normalisation driven by aliases/unit_code_rules.yaml.

The canonical shape is F03-A005 for floors above ground and B01-A005 for
basement floors: floor prefix + two digit floor + dash + zone letter + three
digit unit number. Every accepted input shape is a regex rule in the YAML
file, so a new shape is configuration, not code.
"""
from __future__ import annotations

import unicodedata
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from importers.base import clean_text

CN_DIGITS = {
    "零": 0,
    "一": 1,
    "二": 2,
    "两": 2,
    "三": 3,
    "四": 4,
    "五": 5,
    "六": 6,
    "七": 7,
    "八": 8,
    "九": 9,
}
DASH_TRANSLATION = str.maketrans(
    {
        "－": "-",
        "—": "-",
        "–": "-",
        "−": "-",
        "‐": "-",
        "‑": "-",
        "﹣": "-",
    }
)


def cn_to_int(text: str | None) -> int | None:
    """Convert a Chinese or ASCII floor token to an int (1 to 99)."""
    if text is None:
        return None
    token = text.strip()
    if not token:
        return None
    if token.isdigit():
        return int(token)
    if "十" in token:
        head, _, tail = token.partition("十")
        tens = CN_DIGITS.get(head) if head else 1
        if tens is None:
            return None
        ones = CN_DIGITS.get(tail) if tail else 0
        if ones is None:
            return None
        return tens * 10 + ones
    if len(token) == 1:
        return CN_DIGITS.get(token)
    return None


@dataclass(frozen=True)
class UnitCode:
    code: str
    floor: str
    zone: str
    number: int
    raw: str


class UnitCodeNormalizer:
    """Apply the ordered regex rules and build the canonical code."""

    def __init__(self, spec: dict):
        prefixes = spec.get("floor_prefix") or {}
        self.above_prefix = str(prefixes.get("above", "F"))
        self.below_prefix = str(prefixes.get("below", "B"))
        self.floor_width = int(spec.get("floor_width", 2))
        self.number_width = int(spec.get("number_width", 3))
        self.rules: list[tuple[str, Any, bool]] = []
        for rule in spec.get("rules") or []:
            self.rules.append(
                (
                    str(rule["name"]),
                    re.compile(str(rule["pattern"]), re.IGNORECASE),
                    bool(rule.get("basement")),
                )
            )
        if not self.rules:
            raise ValueError("unit code rule file defines no rules")

    @classmethod
    def from_yaml(cls, path) -> "UnitCodeNormalizer":
        import yaml

        return cls(yaml.safe_load(Path(path).read_text(encoding="utf-8")))

    @staticmethod
    def prepare(raw: Any) -> str | None:
        text = clean_text(raw)
        if text is None:
            return None
        text = unicodedata.normalize("NFKC", text)
        text = text.translate(DASH_TRANSLATION)
        text = " ".join(text.split())
        return text.strip().upper() or None

    def parse_level(self, token: Any, basement: bool = False) -> tuple[int, bool] | None:
        """Return (floor number, is_basement) for tokens like 3, 三, 03, F3, B1."""
        text = (clean_text(token) or "").upper()
        if not text:
            return None
        if text.startswith(self.below_prefix):
            basement = True
            text = text[len(self.below_prefix):]
        elif text.startswith(self.above_prefix):
            text = text[len(self.above_prefix):]
        for marker in ("地下", "负"):
            if text.startswith(marker):
                basement = True
                text = text[len(marker):]
        if text.endswith(self.above_prefix):
            text = text[: -len(self.above_prefix)]
        for marker in ("楼层", "层", "楼"):
            if text.startswith(marker):
                text = text[len(marker):]
            if text.endswith(marker):
                text = text[: -len(marker)]
        text = text.strip()
        if not text:
            return None
        value = cn_to_int(text)
        if value is None or value < 0:
            return None
        return value, basement

    def build(self, level: int, zone: str, number: int, raw: Any, below: bool = False) -> UnitCode:
        prefix = self.below_prefix if below else self.above_prefix
        floor = prefix + str(level).zfill(self.floor_width)
        code = floor + "-" + zone + str(number).zfill(self.number_width)
        return UnitCode(code=code, floor=floor, zone=zone, number=number, raw=str(raw or ""))

    def normalize(self, raw: Any) -> UnitCode | None:
        text = self.prepare(raw)
        if text is None:
            return None
        for _name, pattern, basement in self.rules:
            match = pattern.match(text)
            if match is None:
                continue
            groups = match.groupdict()
            parsed = self.parse_level(groups.get("floor"), basement)
            zone = (groups.get("zone") or "").strip().upper()
            number = (groups.get("number") or "").strip()
            if parsed is None or not zone or not number.isdigit():
                return None
            level, below = parsed
            return self.build(level, zone, int(number), raw, below=below)
        return None

    def floor_code(self, raw: Any) -> str | None:
        """Normalise a floor cell such as 3F, B1, 三层 or 12."""
        parsed = self.parse_level(raw)
        if parsed is None:
            return None
        level, below = parsed
        prefix = self.below_prefix if below else self.above_prefix
        return prefix + str(level).zfill(self.floor_width)
