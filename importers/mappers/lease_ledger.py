"""Lease ledger mapper (source_type=lease_ledger).

Turns a lease ledger extract into canonical lease records: unit code, floor,
unit type, area in 0.01 sqm units, desk count, resolved company and contract,
lease dates, rent in fen (given or derived from a unit price), deposit and
lease status. Row level findings never abort the batch.
"""
from __future__ import annotations

from decimal import Decimal, ROUND_HALF_UP, localcontext
from pathlib import Path
from typing import Any, Mapping, Sequence

from importers.base import (
    BaseMapper,
    LEVEL_ERROR,
    LEVEL_WARNING,
    clean_text,
    date_iso,
    normalize_key,
    parse_area,
    parse_date,
    parse_decimal,
    yuan_to_fen,
)
from importers.mappers.unit_code import UnitCodeNormalizer

BASIS_PER_SQM_DAY = "per_sqm_day"
BASIS_PER_DESK_MONTH = "per_desk_month"

DAYS_PER_YEAR = Decimal("365")
MONTHS_PER_YEAR = Decimal("12")
FEN_PER_YUAN = Decimal("100")
RENT_TOLERANCE_FEN = 100
MAX_AREA_SQM = Decimal("5000")


def parse_free_rent(value: Any) -> tuple[int, bool]:
    """Turn 免租2个月 into 2; 无 into 0; unparsable text returns ok=False."""
    text = clean_text(value)
    if text is None:
        return 0, True
    if text in {"无", "没有", "不含", "0", "0个月", "无免租"}:
        return 0, True
    digits: list[str] = []
    seen_digit = False
    for char in text:
        if char.isdigit():
            digits.append(char)
            seen_digit = True
        elif char == "." and seen_digit:
            digits.append(char)
        elif digits:
            break
    number = parse_decimal("".join(digits)) if digits else None
    if number is None:
        return 0, False
    return int(number.quantize(Decimal("1"), rounding=ROUND_HALF_UP)), True


class LeaseLedgerMapper(BaseMapper):
    """Map lease ledger rows onto lease records, one problem per gap."""

    source_type = "lease_ledger"
    prerequisite_source = "contract_ledger"
    alias_filename = "lease_ledger.yaml"
    rules_filename = "unit_code_rules.yaml"
    required_fields = ("unit_code", "start_on", "contract_no")

    rent_tolerance_fen = RENT_TOLERANCE_FEN
    max_area_sqm = MAX_AREA_SQM

    def __init__(self, companies, contracts, batches, *, alias_path=None, rules_path=None):
        super().__init__(companies, contracts, batches, alias_path=alias_path)
        rules_file = Path(rules_path) if rules_path is not None else self.alias_path.parent / self.rules_filename
        self.unit_codes = UnitCodeNormalizer.from_yaml(rules_file)
        self.value_maps = {
            name: {normalize_key(key): value for key, value in (mapping or {}).items()}
            for name, mapping in (self.spec.get("value_maps") or {}).items()
        }
        self._records_by_key: dict[tuple[str, str], dict[str, Any]] = {}

    def init_stats(self) -> dict[str, int]:
        return {"rent_derived": 0, "natural_key_overrides": 0}

    def run(self, rows: Sequence[Mapping[str, Any]], header: Sequence[str]):
        self._records_by_key = {}
        return super().run(rows, header)

    def lookup(self, map_name: str, raw: Any) -> str | None:
        if raw is None:
            return None
        return (self.value_maps.get(map_name) or {}).get(normalize_key(raw))

    def infer_basis(self, area_sqm: Decimal | None, desk_count: int | None) -> str | None:
        if area_sqm is not None and not desk_count:
            return BASIS_PER_SQM_DAY
        if desk_count and area_sqm is None:
            return BASIS_PER_DESK_MONTH
        if area_sqm is not None:
            return BASIS_PER_SQM_DAY
        return None

    def derive_rent_fen(self, unit_price, basis, area_sqm, desk_count) -> int | None:
        """Monthly rent in fen from a unit price; rounding happens once, at the end."""
        if unit_price is None or basis is None:
            return None
        with localcontext() as ctx:
            ctx.prec = 50
            price = Decimal(unit_price)
            if basis == BASIS_PER_SQM_DAY:
                if area_sqm is None:
                    return None
                total = price * Decimal(area_sqm) * DAYS_PER_YEAR * FEN_PER_YUAN / MONTHS_PER_YEAR
            elif basis == BASIS_PER_DESK_MONTH:
                if not desk_count:
                    return None
                total = price * Decimal(desk_count) * FEN_PER_YUAN
            else:
                return None
            return int(total.quantize(Decimal("1"), rounding=ROUND_HALF_UP))

    def map_row(self, row_no: int, row: Mapping[str, Any]) -> None:
        result = self.result
        header = self.header
        assert result is not None and header is not None
        errors_before = result.error_count

        raw_unit = header.text(row, "unit_code")
        unit = self.unit_codes.normalize(raw_unit) if raw_unit else None
        if unit is None:
            self.problem(
                row_no,
                "unit_code",
                "UNIT_CODE_INVALID",
                LEVEL_ERROR,
                "unit code " + repr(raw_unit) + " matches no configured rule",
                raw_unit,
            )
            return

        raw_floor = header.text(row, "floor")
        floor = unit.floor
        if raw_floor:
            parsed_floor = self.unit_codes.floor_code(raw_floor)
            if parsed_floor is None:
                self.problem(
                    row_no,
                    "floor",
                    "FLOOR_INVALID",
                    LEVEL_ERROR,
                    "floor " + repr(raw_floor) + " is not a recognised floor",
                    raw_floor,
                )
            else:
                floor = parsed_floor

        raw_type = header.text(row, "unit_type")
        unit_type = self.lookup("unit_type", raw_type)
        if unit_type is None:
            code = "UNIT_TYPE_MISSING" if raw_type is None else "UNIT_TYPE_INVALID"
            self.problem(
                row_no,
                "unit_type",
                code,
                LEVEL_ERROR,
                "unit type " + repr(raw_type) + " is not in the configured value map",
                raw_type,
            )

        area_sqm: Decimal | None = None
        raw_area = header.text(row, "area_sqm")
        if raw_area is not None:
            area_sqm = parse_area(raw_area)
            if area_sqm is None:
                self.problem(
                    row_no,
                    "area_sqm",
                    "AREA_INVALID",
                    LEVEL_ERROR,
                    "area " + repr(raw_area) + " is not a number",
                    raw_area,
                )
            elif area_sqm <= 0 or area_sqm > self.max_area_sqm:
                self.problem(
                    row_no,
                    "area_sqm",
                    "AREA_INVALID",
                    LEVEL_ERROR,
                    "area " + str(area_sqm) + " sqm is outside (0, " + str(self.max_area_sqm) + ")",
                    raw_area,
                )
                area_sqm = None

        desk_count: int | None = None
        raw_desks = header.text(row, "desk_count")
        if raw_desks is not None:
            desks = parse_decimal(raw_desks)
            if desks is None or desks < 0 or desks != desks.to_integral_value():
                self.problem(
                    row_no,
                    "desk_count",
                    "DESK_COUNT_INVALID",
                    LEVEL_ERROR,
                    "desk count " + repr(raw_desks) + " is not a non-negative integer",
                    raw_desks,
                )
            else:
                desk_count = int(desks)

        raw_company = header.text(row, "company")
        company = self.companies.find_by_name(raw_company) if raw_company else None
        if company is None:
            self.problem(
                row_no,
                "company",
                "COMPANY_UNMATCHED",
                LEVEL_ERROR,
                "company " + repr(raw_company) + " is not in the CRM company list",
                raw_company,
            )

        raw_contract = header.text(row, "contract_no")
        contract = self.contracts.find_by_no(raw_contract) if raw_contract else None
        if contract is None:
            self.problem(
                row_no,
                "contract_no",
                "CONTRACT_UNMATCHED",
                LEVEL_ERROR,
                "contract " + repr(raw_contract) + " is not in the committed contract ledger",
                raw_contract,
            )
        elif company is not None and normalize_key(company.name) != normalize_key(contract.subject_name):
            self.problem(
                row_no,
                "company",
                "LEASE_CONTRACT_COMPANY_MISMATCH",
                LEVEL_ERROR,
                "lessee " + repr(company.name) + " differs from contract subject " + repr(contract.subject_name),
                raw_company,
            )

        raw_start = header.text(row, "start_on")
        start_on = parse_date(raw_start) if raw_start else None
        if start_on is None:
            self.problem(
                row_no,
                "start_on",
                "START_ON_INVALID",
                LEVEL_ERROR,
                "start date " + repr(raw_start) + " is missing or unparsable",
                raw_start,
            )

        raw_end = header.text(row, "end_on")
        end_on = parse_date(raw_end) if raw_end else None
        if raw_end is not None and end_on is None:
            self.problem(
                row_no,
                "end_on",
                "END_ON_INVALID",
                LEVEL_ERROR,
                "end date " + repr(raw_end) + " is unparsable",
                raw_end,
            )
        if end_on is not None and start_on is not None and end_on < start_on:
            self.problem(
                row_no,
                "end_on",
                "DATE_ORDER_INVALID",
                LEVEL_ERROR,
                "end date " + str(end_on) + " is before start date " + str(start_on),
                raw_end,
            )

        raw_moved = header.text(row, "moved_out_on")
        moved_out_on = parse_date(raw_moved) if raw_moved else None
        if raw_moved is not None and moved_out_on is None:
            self.problem(
                row_no,
                "moved_out_on",
                "MOVE_OUT_DATE_INVALID",
                LEVEL_ERROR,
                "move-out date " + repr(raw_moved) + " is unparsable",
                raw_moved,
            )
        if moved_out_on is not None and start_on is not None and moved_out_on < start_on:
            self.problem(
                row_no,
                "moved_out_on",
                "MOVE_OUT_BEFORE_START",
                LEVEL_ERROR,
                "move-out date " + str(moved_out_on) + " is before start date " + str(start_on),
                raw_moved,
            )

        raw_status = header.text(row, "status_text")
        status = self.lookup("status", raw_status)
        if status is None:
            self.problem(
                row_no,
                "status",
                "LEASE_STATUS_INVALID",
                LEVEL_ERROR,
                "lease status " + repr(raw_status) + " is not in the configured value map",
                raw_status,
            )
        if status == "moved_out" and moved_out_on is None:
            self.problem(
                row_no,
                "moved_out_on",
                "MOVE_OUT_DATE_MISSING",
                LEVEL_WARNING,
                "status is moved_out but the move-out date is empty",
                None,
            )

        raw_free = header.text(row, "free_rent")
        free_rent_months, free_ok = parse_free_rent(raw_free)
        if not free_ok:
            self.problem(
                row_no,
                "free_rent",
                "FREE_RENT_INVALID",
                LEVEL_ERROR,
                "free rent " + repr(raw_free) + " carries no month count",
                raw_free,
            )

        deposit_fen: int | None = None
        raw_deposit = header.text(row, "deposit")
        if raw_deposit is not None:
            deposit = parse_decimal(raw_deposit)
            if deposit is None:
                self.problem(
                    row_no,
                    "deposit",
                    "DEPOSIT_INVALID",
                    LEVEL_ERROR,
                    "deposit " + repr(raw_deposit) + " is not a number",
                    raw_deposit,
                )
            else:
                deposit_fen = yuan_to_fen(deposit)

        raw_rent = header.text(row, "monthly_rent")
        monthly_rent = parse_decimal(raw_rent) if raw_rent else None
        if raw_rent is not None and monthly_rent is None:
            self.problem(
                row_no,
                "monthly_rent",
                "RENT_INVALID",
                LEVEL_ERROR,
                "monthly rent " + repr(raw_rent) + " is not a number",
                raw_rent,
            )

        raw_price = header.text(row, "unit_price")
        unit_price = parse_decimal(raw_price) if raw_price else None
        if raw_price is not None and unit_price is None:
            self.problem(
                row_no,
                "unit_price",
                "UNIT_PRICE_INVALID",
                LEVEL_ERROR,
                "unit price " + repr(raw_price) + " is not a number",
                raw_price,
            )

        raw_basis = header.text(row, "unit_price_basis_text")
        basis = self.lookup("unit_price_basis", raw_basis) if raw_basis else None
        if raw_basis is not None and basis is None:
            self.problem(
                row_no,
                "unit_price",
                "UNIT_PRICE_BASIS_INVALID",
                LEVEL_ERROR,
                "unit price basis " + repr(raw_basis) + " is neither per_sqm_day nor per_desk_month",
                raw_basis,
            )
        if basis is None and unit_price is not None:
            basis = self.infer_basis(area_sqm, desk_count)

        rent_fen: int | None = None
        rent_derived = False
        if monthly_rent is not None:
            rent_fen = yuan_to_fen(monthly_rent)
            if unit_price is not None:
                derived = self.derive_rent_fen(unit_price, basis, area_sqm, desk_count)
                if derived is not None and abs(derived - rent_fen) > self.rent_tolerance_fen:
                    self.problem(
                        row_no,
                        "monthly_rent",
                        "RENT_INCONSISTENT",
                        LEVEL_WARNING,
                        "monthly rent " + str(rent_fen) + " fen and unit price result " + str(derived) + " fen differ by more than " + str(self.rent_tolerance_fen) + " fen",
                        raw_rent,
                    )
        elif unit_price is not None:
            derived = self.derive_rent_fen(unit_price, basis, area_sqm, desk_count)
            if derived is None:
                self.problem(
                    row_no,
                    "monthly_rent",
                    "RENT_BASIS_MISSING",
                    LEVEL_ERROR,
                    "unit price given but the quantity it needs is missing",
                    raw_price,
                )
            else:
                rent_fen = derived
                rent_derived = True
                result.stats["rent_derived"] = result.stats.get("rent_derived", 0) + 1
        else:
            self.problem(
                row_no,
                "monthly_rent",
                "RENT_MISSING",
                LEVEL_ERROR,
                "row has neither monthly rent nor unit price",
                None,
            )

        if result.error_count > errors_before:
            return

        area_x100 = None
        if area_sqm is not None:
            area_x100 = int((area_sqm * Decimal("100")).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
        unit_price_fen = yuan_to_fen(unit_price) if unit_price is not None else None
        start_text = date_iso(start_on)
        record = {
            "unit_code": unit.code,
            "floor": floor,
            "unit_type": unit_type,
            "area_sqm_x100": area_x100,
            "desk_count": desk_count,
            "company_id": company.company_id,
            "contract_id": contract.contract_id,
            "start_on": start_text,
            "end_on": date_iso(end_on),
            "monthly_rent_fen": rent_fen,
            "unit_price_fen": unit_price_fen,
            "unit_price_basis": basis,
            "rent_derived": rent_derived,
            "free_rent_months": free_rent_months,
            "deposit_fen": deposit_fen,
            "status": status,
            "moved_out_on": date_iso(moved_out_on),
            "raw_unit_code": raw_unit,
            "source_row": row_no,
        }
        key = (unit.code, start_text or "")
        previous = self._records_by_key.get(key)
        if previous is not None:
            result.stats["natural_key_overrides"] = result.stats.get("natural_key_overrides", 0) + 1
            for index, existing in enumerate(result.records):
                if existing is previous:
                    del result.records[index]
                    break
            self.problem(
                row_no,
                "unit_code",
                "NATURAL_KEY_OVERRIDE",
                LEVEL_WARNING,
                "natural key " + key[0] + "/" + key[1] + " was already filled by row " + str(previous["source_row"]),
                raw_unit,
            )
        self._records_by_key[key] = record
        result.records.append(record)