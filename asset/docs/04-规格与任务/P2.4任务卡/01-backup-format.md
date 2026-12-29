# 01 · 备份格式与版本清单

**What to build**　为完整备份定义可校验、不可覆盖的版本目录、文件清单和存储索引，并复用现有项目库与交付包格式。

**Blocked by**　无（可立即开始）

**Status:** ready-for-agent

**定稿依据**　P2.4 §4.2～§4.4、§5

## 验收标准

- [ ] 版本目录固定包含 `backup-manifest.json`、`verification.json`、`library/项目库.zip`、`delivery/`、`code/repo.bundle`、`environment/delivery-manifest.json` 和 `frontend/art/` 四张图。
- [ ] `backup-manifest.json`（格式版本 1）记录版本号、创建时间、提交号/分支/远端/工作树状态、输入来源、逐文件相对路径/大小/SHA-256 和计数；文件清单覆盖除自身与 `verification.json` 之外的全部载荷文件。
- [ ] `index.json` 记录当前成功版本、上一成功版本和全部成功版本；首次成功、连续成功、失败创建三种情况下指针变化明确。
- [ ] 项目库 ZIP 继续使用现有格式，P2.3 交付包继续使用现有目录与 `manifest.json`；不新增重复的归档格式，不改写交付包布局。
- [ ] 路径校验拒绝绝对路径、`..`、重复项和符号链接；未知格式版本、缺失文件、大小或摘要不一致均被拒绝。
- [ ] 清单不包含浏览器凭据、模型权重正文或运行库大文件；模型与运行库只登记路径、大小、摘要和版本。
- [ ] 单元测试覆盖合法清单、非法路径、摘要不一致、计数不一致和索引指针变化。

## Comments

## Implementation Report

- 分支：`codex/p24/01-backup-format`
- 实现提交：`51d4db0`（格式与索引初版）、`1f259c8`（两轴评审后加固）
- 变更文件：
  - `backend/manai/backup_format.py`
  - `frontend/tests/test_p24_backup_format.py`
- 实现范围：固定版本目录与清单、`verification.json`、`index.json`、路径/大小/SHA-256/计数校验、符号链接与 Windows junction 拒绝、首次/连续/失败成功的索引指针转换。
- 复用方式：不改变 P2.2 项目库 ZIP 与 P2.3 交付包/清单格式；P2.4 只定义外层版本清单与索引。
- 执行结果：
  - `cd frontend && python -B -X utf8 -m unittest discover -s tests -p "test_p24*.py"` → 15 项通过。
  - `npm --prefix frontend run check` → 通过。
  - `npm --prefix frontend run check:docs` → 通过（6 份文档、18 个脚本）。
  - `npm --prefix frontend run test:p23` → 15 项通过。
  - `npm --prefix frontend run test:p22` → 68 项单元测试、11 项媒体测试、浏览器冒烟通过。
  - `npm --prefix frontend run build` → 通过；新 worktree 首次运行 `test:p22` 因缺少 `frontend/dist` 失败，构建后重跑通过。
- 两轴评审：Spec 发现 Windows junction、验证记录门槛、版本目录名、版本号大小写重复四项问题，均已修复并补回归测试；Standards 的非阻断结构建议已收敛为共享路径常量。无未处理的阻断问题。
- 边界与后续：本卡不实现 CLI、`verify`/`restore`/`list`、操作文档、CI 脚本或真实数据验收（工单 02～05）。后续写入 `verification.json` 时必须包含 `manifest`、`files`、`restore` 三项检查；`created_at`/`verified_at` 需为带时区的 ISO 8601 时间；最终版本目录名必须与清单中的 `version` 一致。
