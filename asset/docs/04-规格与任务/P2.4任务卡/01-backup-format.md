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

## Review — Claude Code

Verdict: CHANGES REQUESTED

审查范围：`codex/p24/01-backup-format` 分支 `fefe560` 相对基线 `7090adc`，对照本卡与 P2.4-SPEC §4.2～§4.4、§5。15 项 P2.4 单元测试本地复跑通过。

Blocking findings：

1. `backend/manai/backup_format.py:267` `validate_manifest` 先对清单中的每个路径执行 `is_file()`/`stat()`/`checksum()`，之后才调用 `_payload_paths(root)` 扫描符号链接与联接。若 `delivery/` 下存在指向版本目录外的 Windows junction，清单中的 `delivery/linked/...` 会先跟随联接读取并哈希目录外文件，随后才报错。应先完成整树 reparse 扫描并确认所有路径仍位于 root 内，再读取载荷。
2. `backend/manai/backup_format.py:391` `read_verification` 未检查 `manifest["commit"]["dirty"] is False`，与 `validate_version` 不一致；篡改或异常的脏工作树版本只要存在 `verification.json`，就会被 `read_verification` 当作成功版本读取。
3. `backend/manai/backup_format.py:237` `backup-manifest.json` 顶层、`commit`、`verification.json`、`index.json` 均未拒绝未知字段（而 `inputs`/`counts` 会拒绝）。带有额外 `credentials`/`weights` 等字段的清单可通过校验，违反“清单不包含浏览器凭据、模型权重正文”的验收约束；`_validate_commit` 还把缺失的 `remote` 键当作 null 接受。
4. `backend/manai/backup_format.py:117` `_write_json` 的 `path.parent.mkdir` 位于 try 之外，`write_index` 的 `storage.mkdir`、`_scan_tree` 的 `os.scandir`、`validate_manifest` 的 `stat()`/`checksum()` 也未捕获 `OSError`；权限不足、路径父级为文件或文件在校验中被删除时会抛出原始 `OSError` 而非 `BackupError`。
5. `backend/manai/backup_format.py:452` `write_index` 直接用传入索引覆盖 `index.json`，不核对磁盘上已有索引的成功版本是否被保留；调用方传入 `new_index()` 或过期快照时会从 `versions` 中丢失已有成功版本，违反“全部成功版本/旧版本继续保留”。

Non-blocking findings：

- `backend/manai/backup_format.py:327` `build_manifest` 构建 `files` 时已对全部载荷执行 `checksum`，随后 `validate_manifest` 再次逐文件 `stat` + `checksum`，完整备份会读取两遍全部文件；应避免重复哈希。
- `backend/manai/backup_format.py:91` `_safe_path` 接受 Windows 尾点别名路径（如 `delivery/foo.`，在本机 Windows 上实际打开 `delivery/foo`）及保留设备名；建议按平台规范化拒绝。
- `frontend/tests/test_p24_backup_format.py:76` 缺少“不可覆盖”回归测试：`build_manifest` 拒绝已存在 `backup-manifest.json`/`verification.json`、`write_verification` 拒绝已存在 `verification.json` 均未被测试覆盖。

## Implementation Report — Claude 评审跟进

- 分支 `codex/p24/01-backup-format`，评审起点 `c22c0e4`，修复提交 `abf1eef`。变更文件为 `backend/manai/backup_format.py` 和 `frontend/tests/test_p24_backup_format.py`。
- 阻断 1 — 原实现已先扫描目录。本次把实际路径与清单的完整比对提前到读取载荷之前，逐项确认解析路径位于版本目录内。真实 Windows 联接及未扫描路径均在打开载荷前被拒绝。
- 阻断 2 — 读取验证记录与校验完整版本共用目录名和工作树检查。已有验证记录也不能让脏工作树通过。
- 阻断 3 — 清单、提交、文件记录、验证记录和索引严格校验字段。提交必须显式提供 `remote`，允许值为 `null`。
- 阻断 4 — 目录创建、扫描、文件状态和摘要读取失败以带路径的 `BackupError` 报告，保留原始异常。
- 阻断 5 — 写索引前校验磁盘历史。拒绝清空、截断、重排或覆盖损坏索引，失败时保留原文件。
- 非阻断 1～3 — 构建时每份载荷只读一次，后续独立验证仍重新计算摘要。拒绝 Windows 尾点、尾空格和保留设备名。补测已有清单或验证记录时不可覆盖。
- 在 `frontend/` 执行 `python -B -X utf8 -m unittest discover -s tests -p "test_p24*.py"`，23 项通过，无跳过。`npm run check`、`npm run check:docs`（6 份文档、18 个脚本）、`npm run build` 均通过。`npm run test:p23` 15 项通过。`npm run test:p22` 68 项单元测试、11 项媒体测试及浏览器冒烟（fixture only）通过。
- `git diff --cached --check` 通过。对 `git diff c22c0e4...abf1eef` 做双轴复查，Standards 和 Spec 均无新增问题。未改 CLI 或执行真实资产演练。索引写入按单写者场景验证，多进程同时更新仍有丢失更新的风险。待 Claude 复审。

## Implementation Report — 并发与凭据评审跟进

- 分支 `codex/p24/01-backup-format`，修复提交 `f8156e8`、`4a235be`。变更文件为 `backend/manai/backup_format.py` 和 `frontend/tests/test_p24_backup_format.py`。
- 远端地址在进入清单前拒绝 URL 中的用户名、密码等认证信息；`backup-manifest.json` 与 `verification.json` 改为不可覆盖发布，即使并发方绕过存在性预检，后写者也会失败且保留原文件。
- `write_index` 在存储锁内检查历史并写入，只允许登记已通过 `validate_version` 的版本；并发更新同一历史时后写者明确失败，不再静默丢失成功版本。
- 在 `frontend/` 执行 `python -B -X utf8 -m unittest discover -s tests -p "test_p24*.py"`，27 项通过。`npm run check`、`npm run check:docs`（6 份文档、18 个脚本）、`npm run build` 均通过。`npm run test:p23` 15 项通过；`npm run test:p22` 68 项单元测试、11 项媒体测试及浏览器冒烟（fixture only）通过。
- 偏差与待决：实现按 P2.4-SPEC 与任务卡保留全部成功版本，但 ADR-0002 仍写“只记录当前成功版本和上一成功版本”，需由 Claude 统一 ADR。索引互斥使用存储根下的 `.index.lock` 持久锁文件；版本目录本身未增加文件。

## Review — Claude Code

Verdict: APPROVED

审查范围：`codex/p24/01-backup-format` 分支 `214c7ad` 相对基线 `7090adc`，对照工单 01 与 P2.4-SPEC §4.2～§4.4、§5。两轴复查通过：Standards 无阻断，Spec 无阻断；此前 5 项阻断与并发、凭据、不可覆盖问题均确认修复，27 项 P2.4 单元测试通过。

非阻断说明：

- ADR-0002 已在 master 统一为“记录当前成功版本、上一成功版本和全部成功版本”（`bbbbfd1`）。
- 不可覆盖发布使用 `os.link`，在不支持硬链接的文件系统（如 exFAT/FAT32 移动盘）会失败；迁移到移动盘时需重新验证。
- 存储根会保留 `.index.lock` 锁文件；版本目录内未新增文件。
- 额外空目录不会被执行树扫描拒绝；后续如需严格固定布局可再收紧。
