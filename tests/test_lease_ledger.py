"""Tests for the lease ledger mapper, unit code rules and the preview CLI."""
from __future__ import annotations

import csv
import json
import subprocess
import sys
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path

import pytest

from importers.mappers.lease_ledger import LeaseLedgerMapper, parse_free_rent
from importers.mappers.unit_code import UnitCodeNormalizer
from importers.stubs import BatchRegistry, CompanyRegistry, ContractRegistry

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "fixtures"
RULES = ROOT / "aliases" / "unit_code_rules.yaml"
NORMALIZER = UnitCodeNormalizer.from_yaml(RULES)

HEADER = [
    "单元编号",
    "楼层",
    "单元类型",
    "建筑面积",
    "工位数",
    "承租企业",
    "关联合同编号",
    "起租日",
    "到期日",
    "月租金",
    "单价",
    "单价口径",
    "免租期",
    "押金",
    "租约状态",
    "退租日期",
]

BASE_ROW = {
    "单元编号": "6F-D05",
    "楼层": "",
    "单元类型": "独立办公室",
    "建筑面积": "88",
    "工位数": "4",
    "承租企业": "星澜智造科技",
    "关联合同编号": "HT-2026-0101",
    "起租日": "2027-01-01",
    "到期日": "2027-12-31",
    "月租金": "",
    "单价": "",
    "单价口径": "",
    "免租期": "无",
    "押金": "17600",
    "租约状态": "在租",
    "退租日期": "",
}


def make_row(**overrides) -> dict:
    row = dict(BASE_ROW)
    row.update(overrides)
    return row


def run_rows(rows, committed=True, header=None):
    companies = CompanyRegistry.from_json(FIXTURES / "companies.json")
    contracts = ContractRegistry.from_json(FIXTURES / "contracts.json")
    batches = BatchRegistry.from_json(FIXTURES / "batch.json") if committed else BatchRegistry.empty()
    mapper = LeaseLedgerMapper(companies, contracts, batches)
    return mapper.run(rows, header or HEADER)


def load_fixture_rows():
    with (FIXTURES / "lease_ledger_40rows.csv").open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        return reader.fieldnames or [], list(reader)


def expected_payload() -> dict:
    return json.loads((FIXTURES / "lease_ledger_expected.json").read_text(encoding="utf-8"))


# --- AC1: six spellings of one unit normalise to one code -------------------

@pytest.mark.parametrize(
    "raw",
    ["3楼A5", "3F-A05", "三层A05", "三层 A5", "3层A5", "F03-A005"],
)
def test_unit_code_normalize(raw):
    parsed = NORMALIZER.normalize(raw)
    assert parsed is not None, "rule missed " + raw
    assert parsed.code == "F03-A005"
    assert parsed.floor == "F03"
    assert parsed.zone == "A"
    assert parsed.number == 5


@pytest.mark.parametrize(
    "raw, code",
    [
        ("B1-A5", "B01-A005"),
        ("B1 A05", "B01-A005"),
        ("地下1层A5", "B01-A005"),
        ("负一层A5", "B01-A005"),
        ("B01-A005", "B01-A005"),
        ("地下2层B7", "B02-B007"),
    ],
)
def test_unit_code_basement_forms(raw, code):
    parsed = NORMALIZER.normalize(raw)
    assert parsed is not None, "rule missed " + raw
    assert parsed.code == code


def test_unit_code_invalid_keeps_raw():
    result = run_rows([make_row(**{"单元编号": "B1 012"})])
    assert result.records == []
    assert [item.code for item in result.problems] == ["UNIT_CODE_INVALID"]
    assert result.problems[0].raw == "B1 012"
    assert result.problems[0].level == "error"


# --- AC2: rent derived from a unit price, checked against hand arithmetic ---

def test_rent_derived_from_sqm_day_price():
    row = make_row(**{"单价": "3.5", "单价口径": "元/㎡/天", "建筑面积": "88", "工位数": ""})
    result = run_rows([row])
    assert result.status == "ok"
    record = result.records[0]
    hand = (Decimal("3.5") * Decimal("88") * Decimal("365") / Decimal("12")).quantize(
        Decimal("0.01"), rounding=ROUND_HALF_UP
    )
    assert record["monthly_rent_fen"] == 936833
    assert Decimal(record["monthly_rent_fen"]) / 100 == hand
    assert record["rent_derived"] is True
    assert record["unit_price_basis"] == "per_sqm_day"
    assert record["unit_price_fen"] == 350


def test_rent_from_per_desk_month_price():
    row = make_row(**{"单价": "800", "单价口径": "元/工位/月", "工位数": "4", "建筑面积": ""})
    result = run_rows([row])
    record = result.records[0]
    assert record["monthly_rent_fen"] == 320000
    assert record["monthly_rent_fen"] == int(Decimal("800") * Decimal("4") * Decimal("100"))
    assert record["rent_derived"] is True
    assert record["unit_price_basis"] == "per_desk_month"


def test_rent_inconsistent_warning():
    row = make_row(**{"月租金": "9400", "单价": "3.5", "单价口径": "元/㎡/天", "建筑面积": "88", "工位数": ""})
    result = run_rows([row])
    assert "RENT_INCONSISTENT" in result.codes()
    record = result.records[0]
    assert record["monthly_rent_fen"] == 940000
    assert record["rent_derived"] is False
    warning = [item for item in result.problems if item.code == "RENT_INCONSISTENT"][0]
    assert warning.level == "warning"


def test_rent_within_tolerance_is_quiet():
    row = make_row(**{"月租金": "9369", "单价": "3.5", "单价口径": "元/㎡/天", "建筑面积": "88", "工位数": ""})
    result = run_rows([row])
    assert "RENT_INCONSISTENT" not in result.codes()
    assert result.records[0]["monthly_rent_fen"] == 936900


def test_rent_missing():
    result = run_rows([make_row()])
    assert [item.code for item in result.problems] == ["RENT_MISSING"]
    assert result.records == []


# --- AC3: lessee and contract subject disagree ------------------------------

def test_company_mismatch():
    row = make_row(**{"承租企业": "归屿文化传播", "关联合同编号": "HT-2026-0105"})
    result = run_rows([row])
    assert result.records == []
    problems = [item for item in result.problems if item.code == "LEASE_CONTRACT_COMPANY_MISMATCH"]
    assert len(problems) == 1
    assert problems[0].level == "error"
    assert problems[0].row == 1
    assert problems[0].field == "company"


# --- AC4: contract ledger not imported -------------------------------------

def test_prerequisite_missing():
    result = run_rows([make_row(**{"单价": "3.5"})], committed=False)
    assert result.status == "blocked"
    assert result.rows_read == 0
    assert result.records == []
    assert [item.code for item in result.problems] == ["PREREQUISITE_MISSING"]
    assert result.problems[0].level == "error"
    assert result.batch_id is None


# --- AC5: forty row rehearsal equals the answer key ------------------------

def test_fixture_payload_equals_answer_key():
    header, rows = load_fixture_rows()
    assert len(rows) == 40
    payload = run_rows(rows, header=header).as_dict()
    expected = expected_payload()
    assert payload["rows_read"] == 40
    assert payload == expected
    assert payload["record_count"] == 28
    assert payload["error_count"] == 11
    assert payload["warning_count"] == 4


def test_preview_cli_matches_expected_answer_file(tmp_path):
    out_path = tmp_path / "lease_preview.json"
    completed = subprocess.run(
        [
            sys.executable,
            "-m",
            "scripts.preview",
            str(FIXTURES / "lease_ledger_40rows.csv"),
            "--out",
            str(out_path),
            "--expected",
            str(FIXTURES / "lease_ledger_expected.json"),
        ],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    assert completed.returncode == 0, completed.stdout + completed.stderr
    assert "rows_read=40" in completed.stdout
    assert "diff_lines=0" in completed.stdout
    assert "byte_equal=true" in completed.stdout


# --- remaining cleaning rules ---------------------------------------------

@pytest.mark.parametrize(
    "raw, expected_x100",
    [("68.5㎡", 6850), ("96平", 9600), ("52.4平方米", 5240), ("22 m2", 2200)],
)
def test_area_suffixes(raw, expected_x100):
    result = run_rows([make_row(**{"建筑面积": raw, "月租金": "5000"})])
    assert result.records[0]["area_sqm_x100"] == expected_x100


@pytest.mark.parametrize("raw", ["0", "-3", "5200", "thirty"])
def test_area_outside_range_rejected(raw):
    result = run_rows([make_row(**{"建筑面积": raw, "月租金": "5000"})])
    assert result.records == []
    assert "AREA_INVALID" in result.codes()


def test_contract_unmatched():
    result = run_rows([make_row(**{"关联合同编号": "HT-2026-0999", "月租金": "17600"})])
    assert [item.code for item in result.problems] == ["CONTRACT_UNMATCHED"]


def test_contract_number_case_and_space_insensitive():
    result = run_rows([make_row(**{"关联合同编号": " ht-2026-0101 ", "月租金": "17600"})])
    assert result.records[0]["contract_id"] == "ctr-2026-0101"


def test_company_unmatched():
    result = run_rows([make_row(**{"承租企业": "青禾未登记企业", "月租金": "17600"})])
    assert [item.code for item in result.problems] == ["COMPANY_UNMATCHED"]


def test_moved_out_without_date_is_warning_only():
    result = run_rows([make_row(**{"租约状态": "已退租", "退租日期": "", "月租金": "17600"})])
    assert [item.code for item in result.problems] == ["MOVE_OUT_DATE_MISSING"]
    assert result.problems[0].level == "warning"
    assert len(result.records) == 1
    assert result.records[0]["status"] == "moved_out"
    assert result.records[0]["moved_out_on"] is None


def test_moved_out_before_start():
    result = run_rows([make_row(**{"租约状态": "已退租", "退租日期": "2026-12-01", "起租日": "2027-01-01"})])
    assert "MOVE_OUT_BEFORE_START" in result.codes()
    assert result.records == []


@pytest.mark.parametrize(
    "raw, months",
    [("免租2个月", 2), ("免租 3 个月", 3), ("2个月", 2), ("无", 0), ("", 0)],
)
def test_free_rent_months(raw, months):
    value, ok = parse_free_rent(raw)
    assert ok is True
    assert value == months


def test_alias_headers():
    header = [
        "房号",
        "所在楼层",
        "单元类型",
        "使用面积",
        "工位数",
        "承租方",
        "合同号",
        "起租日期",
        "到期日期",
        "月租",
        "单价",
        "计价口径",
        "免租",
        "保证金",
        "状态",
        "退租日",
    ]
    row = {
        "房号": "三层 A5",
        "所在楼层": "",
        "单元类型": "固定工位",
        "使用面积": "",
        "工位数": "6",
        "承租方": "星澜智造科技",
        "合同号": "HT-2026-0101",
        "起租日期": "2026/1/1",
        "到期日期": "2026/12/31",
        "月租": "7200",
        "单价": "",
        "计价口径": "",
        "免租": "免租2个月",
        "保证金": "14400",
        "状态": "在租",
        "退租日": "",
    }
    result = run_rows([row], header=header)
    record = result.records[0]
    assert record["unit_code"] == "F03-A005"
    assert record["area_sqm_x100"] is None
    assert record["monthly_rent_fen"] == 720000
    assert record["free_rent_months"] == 2
    assert record["deposit_fen"] == 1440000


def test_natural_key_duplicate_override():
    result = run_rows([make_row(**{"月租金": "7000"}), make_row(**{"月租金": "7500"})])
    assert len(result.records) == 1
    assert result.records[0]["monthly_rent_fen"] == 750000
    assert result.stats["natural_key_overrides"] == 1
    assert "NATURAL_KEY_OVERRIDE" in result.codes()


def test_header_missing_required_column():
    result = run_rows([{"楼层": "3F", "单元类型": "固定工位"}], header=["楼层", "单元类型"])
    assert result.status == "failed"
    assert set(result.codes()) == {"HEADER_MISSING"}
    assert result.rows_read == 0


def test_floor_column_accepts_chinese_floor():
    result = run_rows([make_row(**{"单元编号": "3楼A5", "楼层": "三层", "月租金": "17600"})])
    assert result.records[0]["floor"] == "F03"


def test_desk_count_negative():
    result = run_rows([make_row(**{"工位数": "-2"})])
    assert "DESK_COUNT_INVALID" in result.codes()
    assert result.records == []


def test_date_order_invalid():
    result = run_rows([make_row(**{"起租日": "2027-06-01", "到期日": "2027-01-01"})])
    assert "DATE_ORDER_INVALID" in result.codes()