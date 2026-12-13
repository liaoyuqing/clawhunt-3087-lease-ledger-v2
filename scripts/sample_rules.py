"""Print how each configured unit code shape normalises (AC1 evidence)."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from importers.mappers.unit_code import UnitCodeNormalizer  # noqa: E402

SAMPLES = [
    "3楼A5",
    "3F-A05",
    "三层A05",
    "三层 A5",
    "3层A5",
    "F03-A005",
    "B1-A5",
    "地下1层A5",
    "负一层A5",
    "B1-A5",
    "B1 012",
]

normalizer = UnitCodeNormalizer.from_yaml(ROOT / "aliases" / "unit_code_rules.yaml")
print("raw | code")
for raw in SAMPLES:
    parsed = normalizer.normalize(raw)
    code = parsed.code if parsed is not None else "UNIT_CODE_INVALID"
    print(raw + " | " + code)