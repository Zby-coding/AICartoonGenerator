# 04 · CLI、文档与 CI

**What to build**　把备份能力接入现有命令行、操作文档、自动化测试和 CI，让新环境能按文档复现完整流程。

**Blocked by**　02、03

**Status:** ready-for-agent

**定稿依据**　P2.4 §4.5、§5

## 验收标准

- [ ] `python -m manai backup` 提供 `create`、`verify`、`restore`、`list` 四个子命令，`--help` 可用，参数错误返回非零退出码并给出中文提示。
- [ ] 新增 `asset/docs/03-开发与运行/P2.4-BACKUP.md`，按“导出项目库 ZIP → 生成 P2.3 交付包 → `create` → `verify`/`list` → `restore` → 工作台导入”的顺序给出可复制命令。
- [ ] 文档明确 E 盘独立存储、当前/上一成功版本、不自动删除、不复制模型权重、不读取浏览器凭据，以及恢复后仍需在工作台执行一次“恢复备份”。
- [ ] 更新 `asset/docs/README.md` 与相关运行文档索引；文档命令检查覆盖新增文档中的命令。
- [ ] 新增 `npm run test:p24` 运行 P2.4 单元与集成测试，并接入 GitHub Actions 的无 GPU 检查；`test:p22`、`test:p23`、文档检查、类型检查和构建保持通过。
- [ ] 测试覆盖 CLI 帮助、非法参数、文档命令存在性和无 GPU 的完整小样本流程。

## Comments

## Implementation Report

- 分支：`codex/p24/04-cli-and-docs`；基线 `99fdf5b239ff3ff339b083902c88dcfe36bee9f5`；实现提交 `1083cff55b9c2233e69527351808d59b6b517db0`。
- 变更文件：`backend/manai/__main__.py`、`frontend/tools/check-docs.mjs`、`frontend/tests/test_p24_backup_restore.py`、`frontend/tests/test_p24_docs.py`、`frontend/package.json`、`.github/workflows/check.yml`、`asset/docs/README.md`、`03-开发与运行/` 下的备份手册、P2.3 交付说明、前端工作台与后端服务；本卡仅追加记录。
- 最小实现：复用四个子命令和既有 P2.3/P2.4 夹具，仅补备份参数提示和帮助。文档检查只调用现有参数解析器，不执行手册内容，不改备份协议、业务或依赖。
- 文档：[完整备份与隔离恢复](../../03-开发与运行/P2.4-BACKUP.md) 含从导出到导入的 PowerShell 步骤、失败处理及无 GPU 回归命令。
- 音视频：不适用，本卡不改生成、配音、合成或导出。浏览器回归使用替代素材，不作为真实推理性能数据。

### 检查记录

- 先复现帮助与中文错误 9 个子用例失败、错误文档命令被接受、缺少手册；修后专项通过。PowerShell 解析手册 5 个代码块无语法错误。小样本通过实际 CLI 完成交付打包、创建、列出、校验、恢复，核对 ZIP、交付清单与克隆提交。
- `frontend/`：`npm run test:p24` Windows 80 项（76 通过、4 项平台跳过，197.239s）；WSL 临时副本 `python3 -B -X utf8 -m unittest discover -s tests -p "test_p24*.py"` 80 项（79 通过、1 项 Windows 联接测试跳过，15.303s），两端互补。
- `npm run test:p23` 15 项通过；`npm run test:p22` 68 项工作流、11 项媒体与浏览器冒烟通过。两种画幅均 240 帧、字幕边界偏差 0 帧。`npm run check:docs`（7 份文档、19 个脚本）、`npm run check`、`npm run build`、提交钩子与 `git diff --cached --check` 均通过。
- 仓库根目录：`python -B -X utf8 -m unittest discover -s verify` 57 项、`node --experimental-strip-types --test verify/motion.test.mjs` 7 项均通过。
- 偏差与风险：无范围偏差或待决问题。文档解析按手册单行命令、路径变量写法检查；真实九项目、E 盘及全新浏览器导入留给 05，不以临时样本代替。

## Review — Claude Code (round 1)

Reviewed commit: 80c5596b0a2cee79890401accc9e7420441867f8
Verdict: CHANGES REQUESTED

Blocking findings:

- **Spec 未通过，合并前必须修复。** `P2.4-BACKUP.md:3` 的行内 `python -m manai backup --help` 被 `frontend/tools/check-docs.mjs:36` 漏扫。已独立复现，6 条 Python 命令仅覆盖 5 条，内存替换为 `--hepl` 后文档检查仍通过，实际 CLI 退出码为 2。违反工单 `04-cli-and-docs.md:16` 和 ADR-0001。
- 将该帮助命令移至首个现有 PowerShell 代码块，独立成行。在 `frontend/tests/test_p24_docs.py` 的 `test_guide_workflow` 中断言该完整命令行存在。无需修改扫描器或引入 Markdown 解析器。重跑 `check:docs`、`test:p24`，确认错误拼写能被拦截，提交修复及复验记录后重审。

## Implementation Report

- 分支：`codex/p24/04-cli-and-docs`；修复提交 `ff5c004fb140552ff2229c122cac4f6de00a978b`，对应首轮审核 `cc46a78`。
- 变更文件：[P2.4-BACKUP.md](../../03-开发与运行/P2.4-BACKUP.md)、`frontend/tests/test_p24_docs.py`；本卡只追加复验记录。
- 最小实现：将帮助命令放进首个代码块并增加一条整行断言，不改检查器或 CLI。
- 文档：操作手册 6 条 Python 命令全部独立成行，5 个 PowerShell 代码块语法通过。
- 音视频：不适用，仅修复手册示例的检查覆盖，未改生成或导出。
- 检查结果：新增断言先失败，修后 `python -B -X utf8 -m unittest discover -s tests -p test_p24_docs.py -v` 2 项通过。将手册中的 `--help` 仅在内存中改为 `--hepl`，检查器报第 10 行、退出 1；正常 `npm run check:docs` 通过（7 份文档、19 个脚本）。
- `npm run test:p24` Windows 80 项（76 通过、4 项平台跳过，180.547s）；WSL 同首轮命令 80 项（79 通过、1 项平台跳过，13.110s）。`npm run test:p23` 15 项通过，提交钩子与 `git diff --cached --check` 通过。
- 风险与偏差：无新增风险或待决项。业务与构建未变，P2.2 和构建采用首轮本地结果，合入后由 CI 全量复验。

## Review — Claude Code (round 2)

Reviewed commit: 1fd00c49f7d17ae9be3e9dde379712fcbd1ae97c
Verdict: APPROVED
