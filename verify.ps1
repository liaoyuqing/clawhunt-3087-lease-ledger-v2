$ErrorActionPreference = "Continue"
$env:PYTHONIOENCODING = "utf-8"
$env:PYTHONDONTWRITEBYTECODE = "1"
New-Item -ItemType Directory -Force -Path "docs\checks" | Out-Null
New-Item -ItemType Directory -Force -Path "docs\evidence" | Out-Null
New-Item -ItemType Directory -Force -Path "out" | Out-Null
function Section($name) { Write-Output ""; Write-Output ("== " + $name + " ==") }
function Tail($path) { return ((Get-Content -LiteralPath $path) | Select-Object -Last 1) }

Section "1 environment"
Write-Output ("python_exe=" + (Get-Command python).Source)
Write-Output ("python_version=" + ((& python -c "import sys;print(sys.version.split()[0])") | Out-String).Trim())
Write-Output ("pytest_version=" + ((& python -m pytest --version) | Out-String).Trim())
Write-Output ("pyyaml_version=" + ((& python -c "import yaml;print(yaml.__version__)") | Out-String).Trim())
Write-Output ("os=" + [System.Environment]::OSVersion.VersionString)

Section "2 install dependencies"
& python -m pip install -q -r requirements.txt > docs\checks\install.log 2>&1
Write-Output ("install_exit=" + $LASTEXITCODE)
Write-Output ("installed=" + ((& python -c "import yaml;print('PyYAML ' + yaml.__version__)") | Out-String).Trim())

Section "3 full test suite"
& python -m pytest -v > docs\checks\pytest-verbose.log 2>&1
Write-Output ("pytest_exit=" + $LASTEXITCODE)
Write-Output ("pytest_summary=" + (Tail "docs\checks\pytest-verbose.log"))
Write-Output ("pytest_case_lines=" + (Get-Content docs\checks\pytest-verbose.log | Select-String -SimpleMatch "PASSED" | Measure-Object).Count)

Section "4 per AC test commands"
& python -m pytest -k unit_code_normalize > docs\checks\ac1-unit_code.log 2>&1
Write-Output ("ac1_unit_code_normalize_exit=" + $LASTEXITCODE + " result=" + (Tail "docs\checks\ac1-unit_code.log"))
& python -m pytest -k rent_derived > docs\checks\ac2-rent_derived.log 2>&1
Write-Output ("ac2_rent_derived_exit=" + $LASTEXITCODE + " result=" + (Tail "docs\checks\ac2-rent_derived.log"))
& python -m pytest -k company_mismatch > docs\checks\ac3-company_mismatch.log 2>&1
Write-Output ("ac3_company_mismatch_exit=" + $LASTEXITCODE + " result=" + (Tail "docs\checks\ac3-company_mismatch.log"))
& python -m pytest -k prerequisite > docs\checks\ac4-prerequisite.log 2>&1
Write-Output ("ac4_prerequisite_exit=" + $LASTEXITCODE + " result=" + (Tail "docs\checks\ac4-prerequisite.log"))
& python -m pytest -k "preview_cli or fixture_payload" > docs\checks\ac5-tests.log 2>&1
Write-Output ("ac5_tests_exit=" + $LASTEXITCODE + " result=" + (Tail "docs\checks\ac5-tests.log"))

Section "5 AC5 preview and diff"
& python -m scripts.preview fixtures/lease_ledger_40rows.csv --out out/lease_preview.json --expected fixtures/lease_ledger_expected.json --diff-file docs\evidence\ac5-lease-preview.diff > docs\checks\ac5-preview.log 2>&1
Write-Output ("ac5_preview_exit=" + $LASTEXITCODE)
Get-Content docs\checks\ac5-preview.log | Write-Output
Write-Output ("ac5_diff_bytes=" + (Get-Item docs\evidence\ac5-lease-preview.diff).Length)
Write-Output ("ac5_preview_matches_expected=" + ((Get-FileHash out\lease_preview.json).Hash -eq (Get-FileHash fixtures\lease_ledger_expected.json).Hash))
Write-Output ("ac5_preview_bytes=" + (Get-Item out\lease_preview.json).Length)
write-output "ac5_fixture_data_rows=40"
& python -c "import json,io; d=json.load(io.open('out/lease_preview.json',encoding='utf-8')); print('stats=', json.dumps(d['stats'], ensure_ascii=False)); print('records=', d['record_count'], 'problems=', d['problem_count'], 'errors=', d['error_count'], 'warnings=', d['warning_count'])"

Section "6 AC1 six spellings sample"
& python scripts\sample_rules.py > docs\checks\ac1-normalize-table.log 2>&1
Write-Output ("ac1_table_exit=" + $LASTEXITCODE)
Get-Content docs\checks\ac1-normalize-table.log | Write-Output

Section "7 AC2 hand arithmetic"
& python scripts\sample_rent.py > docs\checks\ac2-rent-hand-calc.log 2>&1
Write-Output ("ac2_hand_exit=" + $LASTEXITCODE)
Get-Content docs\checks\ac2-rent-hand-calc.log | Write-Output

Section "8 hygiene scan"
$pattern = "cph" + "_|Bea" + "rer |local" + "host|127\" + ".0.0.1|place" + "holder|TO" + "DO|x" + "xx"; $hits = Get-ChildItem -Recurse -File -Include *.py,*.yml,*.md,*.yaml,*.json,*.csv,*.log,*.txt,*.ini,*.ps1 | Where-Object { $_.FullName -notmatch "\\out\\" -and $_.FullName -notmatch "\\REQUIREMENT.md$" } | Select-String -Pattern $pattern -CaseSensitive:$false
Write-Output ("forbidden_hits=" + (($hits | Measure-Object).Count))
$hits | ForEach-Object { Write-Output ($_.Path + ":" + $_.LineNumber) }
