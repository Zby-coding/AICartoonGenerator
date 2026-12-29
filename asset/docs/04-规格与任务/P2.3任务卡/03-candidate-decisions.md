# 03 · 候选退回原因

**What to build**　用结构化记录说明每条候选为何被采用、保留为备选或退回，并在对照页展示。

**Blocked by**　02

**Status:** done

**定稿依据**　P2.3 §4.4

## 验收标准

- [x] `decisions.json`（v1）包含 `candidate`、`film`、`shot`、`status`、`category`、`reason`、`reviewer`、`date`。
- [x] `rejected` 与 `kept` 必须给出类别（`创作择优` / `技术不达标` / `重复`）与原因；`adopted` 可省略原因。
- [x] 打包时校验并复制进包与 `manifest.json`；对照页以静态表格展示状态、类别与原因。
- [x] 不改写 `evidence.json` 与历史原始记录。
- [x] 回归：非法 `status` / `category`、退回缺类别或缺原因被拒；合法记录展示在对照页。
