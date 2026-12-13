# LeaseLedgerMapper — 会员空间租约台账清洗（#3087 / S2-IMP-021）

把场地运营方历史台账里的租约行清洗成可直接入库的 `lease` 记录：单元编号归一成
`F03-A005` 形态、面积换成 0.01 平方米整数、只给单价时按公式推导月租金、承租企业
与合同签约主体逐行核对，并把每一处数据缺口变成明确的问题代码，而不是静默填零。

本仓库只依赖标准库与 PyYAML；数据库、CRM 与合同台账以接口桩实现，对接点见第 9 节。

## 1. 目录

| 路径 | 作用 |
| --- | --- |
| `importers/base.py` | 导入框架：问题对象、表头别名解析、金额/面积/日期解析 |
| `importers/mappers/unit_code.py` | 单元编号规范化（规则来自 YAML） |
| `importers/mappers/lease_ledger.py` | `LeaseLedgerMapper`：source_type=lease_ledger |
| `importers/stubs.py` | CompanyAPI / ContractAPI / BatchRepository 接口桩 |
| `aliases/lease_ledger.yaml` | 15 类字段别名与取值映射 |
| `aliases/unit_code_rules.yaml` | 单元编号正则规则表 |
| `fixtures/lease_ledger_40rows.csv` | 40 行虚构样例 |
| `fixtures/lease_ledger_expected.json` | 40 行样例的预期结果答案文件 |
| `fixtures/companies.json` / `contracts.json` / `batch.json` | 桩数据：企业、已放行合同、批次状态 |
| `scripts/preview.py` | 预演命令行：映射 CSV 并与答案文件逐行比对 |
| `scripts/sample_rules.py` / `sample_rent.py` | 单元编号与租金的对照演示 |
| `tests/test_lease_ledger.py` | pytest 用例（46 条） |
| `docs/checks/*.log` | 真实运行日志 |
| `docs/evidence/ac5-lease-preview.diff` | 预演与答案文件的统一 diff（空 = 一致） |

## 2. 环境与依赖

- Python 3.11（实测 3.11.9）；Windows / Linux 均可。
- 运行依赖：`PyYAML==6.0.4`。
- 测试依赖：`pytest==8.3.4`。
- `pytest.ini` 固定 `pythonpath = .` 并关闭未使用的 asyncio 插件，测试可在仓库根直接运行。

```text
python -m pip install -r requirements.txt
```

预期输出：`install_exit=0`，`installed=PyYAML 6.0.4`（见 `docs/checks/install.log`、`docs/checks/verify.log` 第 2 段）。

## 3. 运行

预演（只读，不写库；全仓库只有这一个入口）：

```text
python -m scripts.preview fixtures/lease_ledger_40rows.csv --out out/lease_preview.json \
  --expected fixtures/lease_ledger_expected.json --diff-file docs/evidence/ac5-lease-preview.diff
```

预期输出（实测）：

```text
rows_read=40
records=28
problems=15
errors=11
warnings=4
wrote=out/lease_preview.json
diff_lines=0
byte_equal=true
```

退出码 0；与答案文件有差异时退出码 2 并打印前 40 行 diff，不静默通过。

全量测试：

```text
python -m pytest -v
```

预期输出：`46 passed`，退出码 0（见 `docs/checks/pytest-verbose.log`）。

一键复现全部证据（Windows PowerShell）：`powershell -NoProfile -ExecutionPolicy Bypass -File verify.ps1`，
输出即 `docs/checks/verify.log`。

## 4. 字段对照

目标对象 `lease`。金额一律以「分」存整数，面积以 0.01 平方米整数存。

| 目标字段 | 类型 | 来源别名（任一命中即可） | 清洗规则 |
| --- | --- | --- | --- |
| unit_code | str | 单元编号、房号、工位号、位置、单元号、单元 | 按 `unit_code_rules.yaml` 归一为 `F03-A005` / `B01-A005`；无规则命中记 error `UNIT_CODE_INVALID` 并保留原文 |
| floor | str | 楼层、所在楼层、层数 | 取编号所在层的 `F`/`B` 前缀两位；楼层列有值时以楼层列为准，中文楼层转阿拉伯数字 |
| unit_type | str | 单元类型、类型、业态 | 取值映射：固定工位 fixed_desk、独立办公室 private_office、流动工位 flex_desk、会议室包月 meeting_room_monthly、仓储 storage |
| area_sqm_x100 | int | 面积、建筑面积、使用面积、计价面积 | 去「㎡ / 平方米 / 平米 / 平 / m2」后缀，`×100` 四舍五入；`≤0` 或 `>5000` ㎡ 记 error `AREA_INVALID` |
| desk_count | int | 工位数、工位数量、工位 | 非负整数，否则 error `DESK_COUNT_INVALID` |
| company_id | str | 承租企业、承租方、客户名称、企业名称 | 查 CRM 企业表（名称去空格、大小写与全角折叠）；查不到 error `COMPANY_UNMATCHED` |
| contract_id | str | 关联合同编号、合同编号、合同号 | 查已放行合同台账，编号去空格并大写后匹配；查不到 error `CONTRACT_UNMATCHED` |
| start_on | date | 起租日、起租日期、开始日期、计租起始日 | 支持 `2026-01-01`、`2026/1/1`、`2026.1.1`、`2026年1月1日` |
| end_on | date | 到期日、到期日期、结束日期 | 解析失败 error `END_ON_INVALID`；早于起租日 error `DATE_ORDER_INVALID` |
| monthly_rent_fen | int | 月租金、月租、月租金(元) | 元 × 100 四舍五入到分；缺省时按单价公式推导 |
| unit_price_fen | int | 单价、租金单价、单价(元) | 元 × 100；按平方米每天时单价精度保留到分 |
| unit_price_basis | str | 单价口径、计价口径、单价单位 | 取值映射到 `per_sqm_day` / `per_desk_month`；缺列时按面积或工位数推断 |
| rent_derived | bool | —（派生） | 月租金由单价推导时为 `true`，直接给月租金时为 `false` |
| free_rent_months | int | 免租期、免租、免租月数 | 「免租2个月」→ 2；「无」或空 → 0；无数字 error `FREE_RENT_INVALID` |
| deposit_fen | int | 押金、保证金、押金(元) | 元 × 100 四舍五入到分；非数字 error `DEPOSIT_INVALID` |
| status | str | 租约状态、状态 | 取值映射：在租 active、预定 reserved、已退租 moved_out；其他 error `LEASE_STATUS_INVALID` |
| moved_out_on | date | 退租日期、退租日、搬离日期 | 已退租缺日期 warning `MOVE_OUT_DATE_MISSING`；早于起租日 error `MOVE_OUT_BEFORE_START` |

自然键：`unit_code + start_on`。同键重复行按出现顺序后者覆盖前者，并记 warning `NATURAL_KEY_OVERRIDE`。

## 5. 单元编号规则

目标形态：楼层前缀（地上 `F`、地下 `B`）+ 两位楼层 + `-` + 区域字母 + 三位编号。
规则按顺序匹配，先命中者生效；新增写法只加 YAML 正则，不改代码。

```text
3楼A5       -> F03-A005
3F-A05      -> F03-A005
三层A05     -> F03-A005
三层 A5     -> F03-A005
3层A5       -> F03-A005
F03-A005    -> F03-A005
B1-A5       -> B01-A005
地下1层A5   -> B01-A005
负一层A5    -> B01-A005
B1 012      -> UNIT_CODE_INVALID
```

日志：`docs/checks/ac1-normalize-table.log`。

## 6. 租金公式

| 口径 | 公式 | 步骤 |
| --- | --- | --- |
| per_sqm_day（按平方米每天） | 单价(元/㎡/天) × 面积(㎡) × 365 ÷ 12 × 100 = 月租金(分) | 先乘面积，再乘 365，最后除 12，只在末尾 `ROUND_HALF_UP` 到整分 |
| per_desk_month（按工位每月） | 单价(元/工位/月) × 工位数 × 100 = 月租金(分) | 一次乘法，`ROUND_HALF_UP` 到整分 |

全程 `Decimal`，不用 float 参与分币计算；推导成功置 `rent_derived=true`。
手算对照（`docs/checks/ac2-rent-hand-calc.log`）：

```text
formula         | hand_yuan | hand_fen | mapper_fen | rent_derived
per_sqm_day     | 9368.33   | 936833   | 936833     | True
per_desk_month  | 3200.00   | 320000   | 320000     | True
```

单价与月租金都给、且两者相差超过 100 分时记 warning `RENT_INCONSISTENT`，保留原始月租金不覆盖。

## 7. 问题代码表

| 代码 | 级别 | 含义 | 所在字段 |
| --- | --- | --- | --- |
| PREREQUISITE_MISSING | error | 无 committed 合同台账批次；不读行、不建对象 | — |
| UNIT_CODE_INVALID | error | 单元编号无规则命中，原文保留在 `raw` | unit_code |
| FLOOR_INVALID | error | 楼层列无法识别 | floor |
| UNIT_TYPE_INVALID / UNIT_TYPE_MISSING | error | 单元类型不在映射表 / 为空 | unit_type |
| AREA_INVALID | error | 面积为非数字或不在 (0, 5000] ㎡ | area_sqm |
| DESK_COUNT_INVALID | error | 工位数不是非负整数 | desk_count |
| COMPANY_UNMATCHED | error | 承租企业不在 CRM 企业表 | company |
| CONTRACT_UNMATCHED | error | 关联合同编号不在已放行合同台账 | contract_no |
| LEASE_CONTRACT_COMPANY_MISMATCH | error | 承租企业与合同签约主体不一致 | company |
| START_ON_INVALID / END_ON_INVALID | error | 起租日缺失或不可解析 / 到期日不可解析 | start_on / end_on |
| DATE_ORDER_INVALID | error | 到期日早于起租日 | end_on |
| MOVE_OUT_DATE_INVALID | error | 退租日期不可解析 | moved_out_on |
| MOVE_OUT_BEFORE_START | error | 退租日期早于起租日 | moved_out_on |
| MOVE_OUT_DATE_MISSING | warning | 已退租但缺退租日期 | moved_out_on |
| LEASE_STATUS_INVALID | error | 租约状态不在映射表 | status |
| FREE_RENT_INVALID | error | 免租期写法里取不到月数 | free_rent |
| DEPOSIT_INVALID | error | 押金不是数字 | deposit |
| RENT_INVALID / UNIT_PRICE_INVALID | error | 月租金 / 单价不是数字 | monthly_rent / unit_price |
| UNIT_PRICE_BASIS_INVALID | error | 单价口径既不是按平方米每天也不是按工位每月 | unit_price |
| RENT_MISSING | error | 月租金与单价都为空 | monthly_rent |
| RENT_BASIS_MISSING | error | 只给单价，但公式需要的面积或工位数缺失 | monthly_rent |
| RENT_INCONSISTENT | warning | 单价推导值与给定月租金相差 > 100 分 | monthly_rent |
| NATURAL_KEY_OVERRIDE | warning | 自然键重复，后者覆盖前者 | unit_code |
| HEADER_MISSING | error | 源文件缺必需列（单元编号 / 起租日 / 合同编号） | — |

单行出现任一 error 时该行不入库，其余行照常处理，整批不中断；warning 不阻断入库。

## 8. 逐条测试与预期输出

| AC | 命令 | 预期 | 实测 | 日志 |
| --- | --- | --- | --- | --- |
| 1 六种写法归一 | `python -m pytest -k unit_code_normalize` | `6 passed` | `6 passed, 40 deselected`，EXIT=0 | `docs/checks/ac1-unit_code.log` |
| 2 单价推租金 | `python -m pytest -k rent_derived` | `1 passed` | `1 passed, 45 deselected`，EXIT=0 | `docs/checks/ac2-rent_derived.log` |
| 3 承租企业与合同主体不一致 | `python -m pytest -k company_mismatch` | `1 passed` | `1 passed, 45 deselected`，EXIT=0 | `docs/checks/ac3-company_mismatch.log` |
| 4 合同台账未导入 | `python -m pytest -k prerequisite` | `1 passed` | `1 passed, 45 deselected`，EXIT=0 | `docs/checks/ac4-prerequisite.log` |
| 5 40 行逐行一致 | `python -m scripts.preview ... --expected ...` | `diff_lines=0` | `diff_lines=0 byte_equal=true`，EXIT=0 | `docs/checks/ac5-preview.log`、`docs/evidence/ac5-lease-preview.diff` |

## 9. 对接点（S2-CRM 与合同台账）

`importers/stubs.py` 提供三个接口桩，生产环境按同一签名替换即可：

| 接口 | 方法 | 现实现 | 生产对接 |
| --- | --- | --- | --- |
| CompanyAPI | `find_by_name(name) -> CompanyRef` | `companies.json` | S2-CRM 企业主数据查询 |
| ContractAPI | `find_by_no(contract_no) -> ContractRef` | `contracts.json` | 合同台账导入批次的只读视图 |
| BatchRepository | `committed_batch(source_type) -> BatchRef` | `batch.json` | 导入批次表的 committed 记录 |

`LeaseLedgerMapper.run(rows, header)` 只依赖这三个对象，预演与写库共用同一份输出，避免两套逻辑。
配置与密钥一律从环境变量读取，本仓库不写任何凭据；不引入向境外发送数据的第三方 SDK。

## 10. 数据与保密

全部企业名、合同号、楼宇单元均为虚构，不含任何真实个人信息、企业信息或客户名称。
