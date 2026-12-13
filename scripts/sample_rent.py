"""Show the two rent formulas next to hand arithmetic (AC2 evidence)."""
from __future__ import annotations

import sys
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from importers.stubs import BatchRegistry, CompanyRegistry, ContractRegistry  # noqa: E402
from importers.mappers.lease_ledger import LeaseLedgerMapper  # noqa: E402

HEADER = ["单元编号", "单元类型", "建筑面积", "工位数", "承租企业", "关联合同编号", "起租日", "月租金", "单价", "单价口径", "租约状态"]
FIXTURES = ROOT / "fixtures"


def map_row(row):
    mapper = LeaseLedgerMapper(
        CompanyRegistry.from_json(FIXTURES / "companies.json"),
        ContractRegistry.from_json(FIXTURES / "contracts.json"),
        BatchRegistry.from_json(FIXTURES / "batch.json"),
    )
    result = mapper.run([row], HEADER)
    return result.records[0] if result.records else None


cases = [
    ({"单元编号": "6F-E01", "单元类型": "独立办公室", "建筑面积": "88", "工位数": "4", "承租企业": "星澜智造科技", "关联合同编号": "HT-2026-0101", "起租日": "2027-01-01", "月租金": "", "单价": "3.5", "单价口径": "元/㎡/天", "租约状态": "在租"},
     Decimal("3.5") * Decimal("88") * Decimal("365") / Decimal("12")),
    ({"单元编号": "6F-E02", "单元类型": "固定工位", "建筑面积": "", "工位数": "4", "承租企业": "星澜智造科技", "关联合同编号": "HT-2026-0101", "起租日": "2027-01-01", "月租金": "", "单价": "800", "单价口径": "元/工位/月", "租约状态": "在租"},
     Decimal("800") * Decimal("4")),
]

print("formula | hand_yuan | hand_fen | mapper_fen | rent_derived")
for row, hand in cases:
    record = map_row(row)
    hand_fen = int((hand * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
    label = record["unit_price_basis"]
    print(label + " | " + str(hand.quantize(Decimal("0.01"))) + " | " + str(hand_fen) + " | " + str(record["monthly_rent_fen"]) + " | " + str(record["rent_derived"]))
    assert record["monthly_rent_fen"] == hand_fen, "hand arithmetic disagrees with mapper"
    assert record["rent_derived"] is True
print("all_hand_calcs_match=true")