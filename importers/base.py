"""Import framework primitives shared by every source mapper.

Three concerns stay apart here: problem reporting, header alias resolution and
the value parsers every mapper reuses (money, area, dates, identifiers).
"""
from __future__ import annotations

import unicodedata
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path
from typing import Any, Mapping, Protocol, Sequence

LEVEL_ERROR = "error"
LEVEL_WARNING = "warning"

MONEY_NOISE = ("人民币", "元", "￥", "¥", "/月", "每月")
AREA_SUFFIXES = ("平方米", "平方", "平米", "m2", "平")


def clean_text(value: Any) -> str | None:
    """NFKC-normalise, collapse whitespace, return None for empty input."""
    if value is None:
        return None
    text = unicodedata.normalize("NFKC", str(value))
    text = " ".join(text.split())
    return text or None


def normalize_key(value: Any) -> str:
    """Comparison key: no whitespace, case folded, full width folded."""
    cleaned = clean_text(value)
    if cleaned is None:
        return ""
    return "".join(cleaned.split()).casefold()


def loose_key(value: Any) -> str:
    """normalize_key with anything inside ASCII parentheses dropped."""
    key = normalize_key(value)
    parts: list[str] = []
    depth = 0
    for char in key:
        if char == "(":
            depth += 1
        elif char == ")":
            depth = max(depth - 1, 0)
        elif depth == 0:
            parts.append(char)
    return "".join(parts)


def parse_decimal(value: Any) -> Decimal | None:
    """Parse a money or count cell; currency words and thousands seps are dropped."""
    cleaned = clean_text(value)
    if cleaned is None:
        return None
    for noise in MONEY_NOISE:
        cleaned = cleaned.replace(noise, "")
    cleaned = cleaned.replace(",", "").replace(" ", "")
    if cleaned in {"", "-", "--", "/"}:
        return None
    try:
        return Decimal(cleaned)
    except InvalidOperation:
        return None


def parse_area(value: Any) -> Decimal | None:
    """Parse an area cell such as 68.5 sqm, 96 ping or 52.4 square metre."""
    cleaned = clean_text(value)
    if cleaned is None:
        return None
    text = cleaned.replace(",", "")
    folded = text.casefold()
    for suffix in AREA_SUFFIXES:
        if folded.endswith(suffix):
            text = text[: len(text) - len(suffix)].strip()
            break
    return parse_decimal(text)


def yuan_to_fen(amount: Decimal) -> int:
    """Round a yuan amount to whole fen, half up."""
    return int((amount * Decimal("100")).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def parse_date(value: Any) -> date | None:
    """Parse 2026-01-01, 2026/1/1, 2026.1.1 or 2026 year 1 month 1 day."""
    cleaned = clean_text(value)
    if cleaned is None:
        return None
    candidate = cleaned.replace("年", "-").replace("月", "-").replace("日", "")
    if " " in candidate:
        candidate = candidate.split(" ")[0]
    candidate = candidate.replace("/", "-").replace(".", "-")
    parts = [part for part in candidate.split("-") if part]
    if len(parts) != 3:
        return None
    try:
        year, month, day = (int(part) for part in parts)
    except ValueError:
        return None
    try:
        return date(year, month, day)
    except ValueError:
        return None


def date_iso(value: date | None) -> str | None:
    return value.isoformat() if value is not None else None


def normalize_identifier(value: Any) -> str | None:
    """Contract numbers compare case and space insensitive."""
    cleaned = clean_text(value)
    if cleaned is None:
        return None
    return "".join(cleaned.split()).upper()


@dataclass(frozen=True)
class Problem:
    """One row level finding; severity decides whether the row is kept."""

    row: int
    field: str | None
    code: str
    level: str
    message: str
    raw: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "row": self.row,
            "field": self.field,
            "code": self.code,
            "level": self.level,
            "message": self.message,
            "raw": self.raw,
        }


@dataclass(frozen=True)
class CompanyRef:
    company_id: str
    name: str


@dataclass(frozen=True)
class ContractRef:
    contract_id: str
    contract_no: str
    subject_name: str


@dataclass(frozen=True)
class BatchRef:
    batch_id: str
    source_type: str
    status: str


@dataclass
class ImportResult:
    source_type: str
    status: str = "ok"
    batch_id: str | None = None
    rows_read: int = 0
    records: list[dict[str, Any]] = field(default_factory=list)
    problems: list[Problem] = field(default_factory=list)
    stats: dict[str, int] = field(default_factory=dict)

    @property
    def error_count(self) -> int:
        return sum(1 for item in self.problems if item.level == LEVEL_ERROR)

    @property
    def warning_count(self) -> int:
        return sum(1 for item in self.problems if item.level == LEVEL_WARNING)

    def codes(self) -> list[str]:
        return [item.code for item in self.problems]

    def as_dict(self) -> dict[str, Any]:
        return {
            "source_type": self.source_type,
            "status": self.status,
            "batch_id": self.batch_id,
            "rows_read": self.rows_read,
            "record_count": len(self.records),
            "problem_count": len(self.problems),
            "error_count": self.error_count,
            "warning_count": self.warning_count,
            "stats": dict(sorted(self.stats.items())),
            "problems": [item.as_dict() for item in self.problems],
            "records": self.records,
        }


class CompanyAPI(Protocol):
    def find_by_name(self, name: str | None) -> CompanyRef | None:
        ...


class ContractAPI(Protocol):
    def find_by_no(self, contract_no: str | None) -> ContractRef | None:
        ...


class BatchRepository(Protocol):
    def committed_batch(self, source_type: str) -> BatchRef | None:
        ...


class HeaderMap:
    """Resolve a source header row against the configured alias lists."""

    def __init__(self, header: Sequence[str], field_aliases: Mapping[str, Sequence[str]]):
        self.header = list(header)
        self.field_aliases = field_aliases
        self.mapping: dict[str, str] = {}
        exact: dict[str, str] = {}
        loose: dict[str, str] = {}
        for name in self.header:
            exact.setdefault(normalize_key(name), name)
            loose.setdefault(loose_key(name), name)
        for field_name, aliases in field_aliases.items():
            for alias in aliases:
                key = normalize_key(alias)
                if key in exact:
                    self.mapping[field_name] = exact[key]
                    break
                candidate = loose.get(loose_key(alias))
                if candidate is not None:
                    self.mapping[field_name] = candidate
                    break

    def missing(self, required: Sequence[str]) -> list[str]:
        return [name for name in required if name not in self.mapping]

    def text(self, row: Mapping[str, Any], field_name: str) -> str | None:
        source = self.mapping.get(field_name)
        if source is None:
            return None
        return clean_text(row.get(source))


class BaseMapper:
    """Template: prerequisite gate, header aliases, row loop, final sort."""

    source_type = ""
    prerequisite_source = ""
    alias_filename = ""
    required_fields: tuple[str, ...] = ()

    def __init__(self, companies, contracts, batches, *, alias_path=None):
        self.companies = companies
        self.contracts = contracts
        self.batches = batches
        self.alias_path = Path(alias_path) if alias_path is not None else self.default_alias_path()
        self.spec = self.load_spec(self.alias_path)
        self.header: HeaderMap | None = None
        self.result: ImportResult | None = None

    def default_alias_path(self) -> Path:
        root = Path(__file__).resolve().parents[1]
        return root / "aliases" / self.alias_filename

    @staticmethod
    def load_spec(path: Path) -> dict:
        import yaml

        return yaml.safe_load(Path(path).read_text(encoding="utf-8"))

    def init_stats(self) -> dict[str, int]:
        return {}

    def run(self, rows: Sequence[Mapping[str, Any]], header: Sequence[str]) -> ImportResult:
        materials = list(rows)
        result = ImportResult(source_type=self.source_type, stats=self.init_stats())
        self.result = result
        batch = None
        if self.prerequisite_source:
            batch = self.batches.committed_batch(self.prerequisite_source)
            if batch is None:
                result.status = "blocked"
                result.problems.append(
                    Problem(
                        row=0,
                        field=None,
                        code="PREREQUISITE_MISSING",
                        level=LEVEL_ERROR,
                        message="no committed " + self.prerequisite_source + " batch; ingest that ledger first",
                    )
                )
                return result
        result.batch_id = batch.batch_id if batch is not None else None
        self.header = HeaderMap(header, self.spec.get("fields") or {})
        missing = self.header.missing(self.required_fields)
        if missing:
            result.status = "failed"
            for field_name in missing:
                result.problems.append(
                    Problem(
                        row=0,
                        field=field_name,
                        code="HEADER_MISSING",
                        level=LEVEL_ERROR,
                        message="source file has no column for " + field_name,
                    )
                )
            return result
        for index, row in enumerate(materials, start=1):
            result.rows_read += 1
            self.map_row(index, row)
        self.finalize()
        return result

    def map_row(self, row_no: int, row: Mapping[str, Any]) -> None:
        raise NotImplementedError

    def problem(self, row_no, field_name, code, level, message, raw=None) -> None:
        assert self.result is not None
        self.result.problems.append(
            Problem(row=row_no, field=field_name, code=code, level=level, message=message, raw=raw)
        )

    def finalize(self) -> None:
        result = self.result
        assert result is not None
        result.problems.sort(key=lambda item: (item.row, item.code, item.field or ""))
        result.records.sort(key=lambda item: (item["unit_code"], item["start_on"], item["source_row"]))
        result.stats.update(
            {
                "rows_read": result.rows_read,
                "records_kept": len(result.records),
                "errors": result.error_count,
                "warnings": result.warning_count,
            }
        )
        result.stats = dict(sorted(result.stats.items()))