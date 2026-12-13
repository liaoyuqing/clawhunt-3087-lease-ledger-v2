"""Preview a lease ledger extract: map every row, write the result as JSON.

Nothing is written to a database. The same mapper instance is used by the
loader, so the preview and the real import cannot drift apart.
"""
from __future__ import annotations

import argparse
import csv
import difflib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from importers.mappers.lease_ledger import LeaseLedgerMapper  # noqa: E402
from importers.stubs import BatchRegistry, CompanyRegistry, ContractRegistry  # noqa: E402

FIXTURES = ROOT / "fixtures"


def load_rows(path):
    with Path(path).open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        return reader.fieldnames or [], list(reader)


def build_mapper(fixtures=FIXTURES) -> LeaseLedgerMapper:
    fixtures = Path(fixtures)
    return LeaseLedgerMapper(
        CompanyRegistry.from_json(fixtures / "companies.json"),
        ContractRegistry.from_json(fixtures / "contracts.json"),
        BatchRegistry.from_json(fixtures / "batch.json"),
    )


def render(payload) -> str:
    return json.dumps(payload, ensure_ascii=False, indent=2) + "\n"


def run_preview(csv_path, out_path, fixtures=FIXTURES):
    header, rows = load_rows(csv_path)
    result = build_mapper(fixtures).run(rows, header)
    text = render(result.as_dict())
    target = Path(out_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8", newline="\n")
    return result, text


def compare(actual_text, expected_path):
    expected_text = Path(expected_path).read_text(encoding="utf-8")
    diff = list(
        difflib.unified_diff(
            expected_text.splitlines(),
            actual_text.splitlines(),
            fromfile="expected",
            tofile="actual",
            lineterm="",
        )
    )
    return expected_text, diff


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Preview lease ledger mapping results.")
    parser.add_argument("csv", help="lease ledger csv file")
    parser.add_argument("--out", required=True, help="preview json output path")
    parser.add_argument("--expected", help="answer key json file to diff against")
    parser.add_argument("--diff-file", help="write the unified diff to this path")
    parser.add_argument("--fixtures", default=str(FIXTURES), help="directory holding the stub data files")
    args = parser.parse_args(argv)

    result, text = run_preview(args.csv, args.out, args.fixtures)
    print("rows_read=" + str(result.rows_read))
    print("records=" + str(len(result.records)))
    print("problems=" + str(len(result.problems)))
    print("errors=" + str(result.error_count))
    print("warnings=" + str(result.warning_count))
    print("wrote=" + str(args.out))

    if args.expected:
        expected_text, diff = compare(text, args.expected)
        print("diff_lines=" + str(len(diff)))
        print("byte_equal=" + str(expected_text == text).lower())
        if args.diff_file:
            diff_path = Path(args.diff_file)
            diff_path.parent.mkdir(parents=True, exist_ok=True)
            diff_path.write_text("\n".join(diff) + ("\n" if diff else ""), encoding="utf-8", newline="\n")
            print("diff_file=" + str(args.diff_file))
        if diff or expected_text != text:
            for line in diff[:40]:
                print(line)
            return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())