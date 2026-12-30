# 03 · 校验、恢复与列表

**What to build**　让操作者能校验任意版本、列出当前和上一成功版本，并把版本（含回滚到上一成功版本）恢复到新的空目录而不覆盖现有项目或指针。

**Blocked by**　01、02

**Status:** ready-for-agent

**定稿依据**　P2.4 §4.3～§4.7、§5，ADR-0002，术语表「完整备份 / 成功版本 / 当前成功版本 / 上一成功版本 / 隔离恢复」

## 定稿范围与边界（2026-12-30 用户确认）

- 本卡实现 `verify`、`restore`、`list` 三个功能及其最小 CLI 接入，不实现文档、`npm run test:p24`、CI 或真实九项目验收（分别归 04、05）。
- P2.4 全程无 GPU/模型推理任务。本卡测试只用小样本临时目录 fixture，最小化临时副本数量；不触碰真实 E 盘备份、真实项目库或模型权重。
- 协同方式：本卡由 `agent-loop.ps1` 交给 Codex 在 `codex/p24/03-restore-list-rollback` 独立 worktree 实现，Claude 按 Standards + Spec 两轴审核，批准前不合并、不修改 `master`。

## 验收标准

### 1. CLI 最小接入（`backend/manai/__main__.py`）

- [ ] `python -m manai backup verify <版本目录>`、`python -m manai backup restore <版本目录> --out <新目录>`、`python -m manai backup list --storage <独立存储目录>` 在 `backend/` 下可执行。
- [ ] 本卡只增加这三个子命令的 parser、`--out`/`--storage` 必填参数与 `main()` 分派；保留现有 `create` 参数与行为。`--help` 可用，非法/缺失参数与非零失败由 `argparse`/异常退出保证非零退出码。文案统一与中文参数提示打磨归 04，本卡不做无关重构。
- [ ] 成功返回退出码 0 并输出简明结果；任何校验、恢复或列表失败返回非零退出码（复用 `__main__.py` 现有异常出口或等价处理），失败时不打印虚假成功提示。

### 2. `verify`（只读、独立复核）

- [ ] 先复用 `backup_format.validate_version(root)`（覆盖版本清单、`verification.json`、目录名与版本号一致、`commit.dirty is False`、全部载荷路径/计数/大小/SHA-256、符号链接与 Windows 联接拒绝）；不信任历史 `verification.json` 代替本次复核。
- [ ] 交付包复用 `backup.py` 的 `_check_delivery(root / DELIVERY_DIR, verify_hashes=True)`，核对 `delivery/manifest.json`、entry/launcher 及禁入文件规则。
- [ ] 项目库 ZIP 复用 `archive.restore` 在**系统临时目录**内恢复校验。调用时 `jobs` 命名空间须满足：`root` 指向该临时目录下已存在的空目录、`jobs={}`、`lock` 为已创建锁实例（`archive.restore` 内部会执行 `TemporaryDirectory(dir=jobs.root)`）。临时目录退出即清理，不留在版本目录或存储目录。
- [ ] Git bundle 复用 `_git` 或等价子进程执行 `git bundle verify <root/code/repo.bundle>`，并克隆到系统临时目录，断言克隆 `HEAD`（完整 40 位 SHA）与 `manifest["commit"]["head"]` 解析出的完整提交号一致（禁止短 SHA 字符串直接等值比较）。
- [ ] 环境清单与环境图片一致性：读取 `environment/delivery-manifest.json`（`version == 1`、`images` 结构有效），其 `commit.head` 与 `manifest["commit"]["head"]` 一致；四张图 `frontend/art/{anime,cards,film,keyart}.png` 的大小与 SHA-256 和环境清单 `images` 记录一致。
- [ ] 错误信息包含具体相对路径（如 `delivery/...`、`library/项目库.zip`、`code/repo.bundle`、`environment/delivery-manifest.json`）与失败原因（缺文件、大小或 SHA-256 不一致、bundle 损坏或提交不符、ZIP 恢复失败、环境清单不符）。
- [ ] 全程只读：不调用 `write_index`、`promote_success` 或 `_storage_lock`，不创建/修改 `.index.lock`，不改写版本目录（除访问元数据外不改动任何文件内容、不新增文件）、`index.json` 或当前/上一成功版本。除 `backend/manai/__main__.py` 入口接入与必要最小复用调整外，不改动 01/02 已获批的格式与晋升规则。

### 3. `restore`（先验后写、只写新空目录）

- [ ] 先完整执行第 2 节 `verify`；源版本校验失败时不创建目标内容、不修改 `--out` 中已有内容。
- [ ] 目标 `--out` 必须不存在（可含尚不存在的父目录）或是**存在的空目录**；若存在则拒绝符号链接、Windows 联接、非目录和任何非空目录（含隐藏文件）。不得删除、覆盖或清空非空目标中的已有文件。
- [ ] 恢复流程在目标所在文件系统的同级临时 staging 目录准备并复核，再落入 `--out`（若 `--out` 事先不存在则重命名落位；若为空目录已存在则把已复核内容移入）。任一步失败时清理 staging，已存在的 `--out` 保持原样（仍为空），绝不留下半成品。
- [ ] 落位后的 `<out>` 保留版本原有载荷相对路径：`library/项目库.zip`、`delivery/...`、`code/repo.bundle`、`environment/delivery-manifest.json`、`frontend/art/{anime,cards,film,keyart}.png`；另外将 `code/repo.bundle` 克隆到 `<out>/repo`。**不要**对 `<out>` 调用 `validate_manifest`（`repo/` 不在源清单中），改为逐条核对 `manifest["files"]` 对应 `<out>/<path>` 的大小与 SHA-256 一致，且 `<out>/repo` 的 `HEAD` 与 `manifest["commit"]["head"]` 完整提交号一致。
- [ ] 恢复出的项目库 ZIP 仅供操作者后续在工作台手动「恢复备份」，本命令不导入浏览器/服务端项目库、不启动浏览器自动化。
- [ ] 回滚到上一成功版本**不新增** `rollback` 子命令：直接 `restore <storage>/versions/<previous> --out <新目录>` 走同一入口。`restore` 全程不修改源版本、不调用 `write_index`、不创建或修改 `.index.lock`，存储的 `index.json` 及 `current`/`previous` 指针完全不变，也不删除任何旧版本。

### 4. `list`（只读索引视图）

- [ ] 只读取 `backup_format.read_index(storage)`（内部用 `_read_json` 纯读，不触碰锁文件），不扫描 `versions/` 猜测成功版本。
- [ ] 输出包含：当前成功版本（`current`，为 `null` 时如实显示）、上一成功版本（`previous`，首次成功为 `null` 时如实显示）和全部成功版本列表（`versions` 按晋升顺序，逐项标注是否为 `current` / `previous` 并附对应 `versions/<version>` 路径）。
- [ ] 未登记进 `index.json` 的 `.stage-*` 暂存目录、失败残留目录或手工放入 `versions/` 但未登记的目录一律不显示为成功版本。
- [ ] `index.json` 缺失、JSON 损坏或 `validate_index` 结构校验失败时明确报错并返回非零，不猜测、不修复、不新建索引，且不创建 `.index.lock`。

### 5. 最小修改文件范围

- 允许修改：`backend/manai/__main__.py`（仅 03 子命令与分派）、`backend/manai/backup.py`（实现 `verify`/`restore`/`list` 及必要的纯辅助函数，不改变已获批 `create` 语义）、新增 `frontend/tests/test_p24_backup_restore.py`、本工单（仅在 `## Comments` 下追加报告）。
- 除上述文件外不修改其他文件，不新增模块、不新增依赖、不改 `package.json`/文档/CI。

### 6. 测试与必跑检查

- [ ] 新增 `frontend/tests/test_p24_backup_restore.py`，风格与 `test_p24_backup_create.py` 一致，全部使用 `tempfile` 小样本（小 ZIP、极小交付目录含独立 `entry` 与 `launcher`、小 Git 仓库 bundle、环境清单与四张小图），并在临时 Git 仓库内构造干净已提交的 HEAD（不依赖真实仓库工作树或 E 盘）。可用 `backup.create(..., root=<临时仓库>)` 造真实成功版本。
- [ ] 测试至少覆盖：合法 `verify`/`restore`/`list` 通过 CLI 子进程与函数入口；删除载荷文件（报相对路径）、篡改 1 字节（报大小或摘要）、篡改载荷并同步改 `backup-manifest.json` 摘要后的 bundle 损坏或提交不匹配（`git bundle verify` 失败或克隆 HEAD 不符，验证 `verify` 不只看清单摘要）、篡改环境清单提交或四图内容、ZIP 内容损坏、非空 `--out`（含隐藏文件，确认原文件内容不变）、不存在的 `--out` 与已存在的空 `--out` 均成功、源版本与 `index.json` 恢复前后字节不变。
- [ ] 索引与列表测试：连续两次成功创建后 `list` 正确标出 `current`/`previous`/`versions`；手工放入 `.stage-x` 或未登记目录不出现在成功版本列表；`index.json` 缺失与损坏时 `list` 非零失败且不生成 `.index.lock`；对 `previous` 版本执行 `restore` 后 `current`/`previous`/`versions` 及源版本字节均不变；未预先存在 `.index.lock` 的存储在 `verify`/`restore`/`list` 后仍不生成 `.index.lock`。
- [ ] 必跑检查（在 worktree 的 `frontend/` 下执行并记录精确结果）：
  - `python -B -X utf8 -m unittest discover -s tests -p "test_p24*.py"`（全部通过、0 失败；记录运行数与耗时）
  - `npm run test:p23`
  - `npm run check`
  - `npm run check:docs`
  - 并在 `backend/` 下对临时 fixture 实测三条 `python -B -m manai backup verify/restore/list` 命令返回 0，以及篡改/非空目标用例返回非零。
  - `test:p22`、`build` 与 `npm run test:p24` 脚本归工单 04，本卡不要求运行；若本机 worktree 的 pre-commit 钩子（`npm --prefix frontend run check` 与 `check:docs`）因缺少 `frontend/node_modules` 失败，可将 `master` 工作树已有的 `frontend/node_modules` 目录联接（junction）挂到本 worktree（`node_modules/` 已被 gitignore，不入库、不提交）；不得使用 `--no-verify` 跳过钩子。
- [ ] 提交前自验工单格式：Codex 只能在 `## Comments` 下追加 `## Implementation Report`（后续轮次也只能追加新的 `## Implementation Report` 二级标题，不得新增其他二级标题、不得改写已有正文，且不得出现 `Verdict:` 行）。报告必须包含分支、提交、变更文件、执行命令与精确结果（含「检查记录」或「测试结果」字样）、偏差/风险/边界说明。提交后工作树必须干净。

## Comments

## Implementation Report

- 分支 `codex/p24/03-restore-list-rollback`，基线 `2ac37f125fc284de93bf3f7f95772978a73e6760`，实现提交 `b51efdeab2e9aecd8b72a6fcee8413a500c0dad3`。本报告单独提交。
- 变更文件为 `backend/manai/__main__.py`、`backend/manai/backup.py`、`frontend/tests/test_p24_backup_restore.py` 和 `asset/docs/04-规格与任务/P2.4任务卡/03-restore-list-rollback.md`（仅追加报告）。
- 新增 verify、restore、list。独立复核交付包、环境图片、ZIP 与代码包，恢复在同级暂存目录和落位后分别核对载荷与完整 HEAD。上一成功版本使用同一恢复入口。列表只读索引。未改 create、格式、晋升或指针规则。

### 检查记录

在 `frontend/` 执行以下命令。

- `python -B -X utf8 -m unittest discover -s tests -p "test_p24_backup_restore.py"` 实现前 5 项耗时 11.681s，2 failures、3 errors。实现后首次 5 项耗时 20.608s，OK。随后补充锁路径、Windows 联接与落位后失败回退断言，随全套运行均通过。
- `python -B -X utf8 -m unittest discover -s tests -p "test_p24*.py"` 退出 1，51 项耗时 83.153s，48 通过、0 failures、3 errors。新增 5 项全部通过。既有 `test_p24_backup_create.py` 的 `test_existing_version_permissions_are_revalidated`、`test_nested_version_directories_are_revalidated`、`test_permissions` 在 `icacls <临时目录> /grant *S-1-1-0:(OI)(CI)R` 返回 4294967295 时抛出 CalledProcessError，未到达权限断言。
- `npm run test:p23` 退出 0，15 项耗时 7.114s，OK。
- `npm run check` 退出 0，TypeScript 无诊断。`npm run check:docs` 退出 0，6 份文档、18 个脚本通过。

在 `backend/` 使用临时 Git 仓库和小样本执行以下检查。

- `python -B -m manai backup verify <版本目录>`、`python -B -m manai backup restore <版本目录> --out <新目录>`、`python -B -m manai backup list --storage <存储目录>` 均退出 0，版本为 `20261230T040657Z-74dada5ef29f44e7b71ad67b9d880b44`，previous 为 null，未生成 .index.lock。重复恢复到同一非空目标退出 1，提示目标必须不存在或为空。改写 anime.png 一个字节后 verify 退出 1，提示 `frontend/art/anime.png 摘要不一致`。两项失败的标准输出均为空。
- `python -B -m manai backup <verify|restore|list> --help` 分别退出 0，三条命令省略必填参数均退出 2。
- 单独诊断中，系统 `icacls.exe /?` 和只读 `icacls.exe .` 均退出 -1，无输出。补充执行 `python -B -X utf8 -` 临时脚本，用 PowerShell Get-Acl、AddAccessRule、Set-Acl 在临时存储根、版本目录和 library 子目录分别授予并核实相同的 Everyone 可继承读取权限。三次 create 均按预期拒绝并点名目录，首次未创建 versions，后两次索引未变且源版本复验通过。脚本退出 0，输出 `3 ACL cases passed`。未替换系统工具或修改旧测试。
- 仓库根目录 `git diff --cached --check` 退出 0。实现提交的 pre-commit 类型检查和文档检查均通过。

### 偏差、风险与开放问题

- P2.4 原命令未达到全绿要求。补充 ACL 检查独立通过，仍需在 icacls 正常的 Windows 环境复跑原套件。系统工具退出原因未确定，无产品决策问题。
- 仅验证临时样本和可捕获异常下的回退。已有空目录逐项落位期间若进程被强制终止，无法执行异常清理。未触碰真实备份、项目库、模型或 GPU。按卡片范围未运行 test:p22、build、test:p24 或真实九项目验收。未合并。

## Review — Claude Code (round 1)

Verdict: CHANGES REQUESTED

Blocking findings:

1. **Standards — destination isolation.** `backend/manai/backup.py:377-388` checks destination emptiness once before moving staged children individually. If another process adds an unrelated file during publication, `_check_restored` ignores it and restoration can report success into a mixed directory. This violates ADR-0002 decision 6 and ticket §3. Detect unexpected destination entries before accepting publication, preserve unrelated files during rollback, and add a regression test.

2. **Spec — mandatory test gate unmet.** `asset/docs/04-规格与任务/P2.4任务卡/03-restore-list-rollback.md:62,83` requires the full P2.4 suite to pass. The recorded run exited 1 with 48 passes and 3 errors across 51 tests. The `icacls` failure appears environmental, but supplementary PowerShell checks do not satisfy the required command. Rerun the unchanged suite in a working Windows ACL environment and append exact passing results.

## Implementation Report

- 分支 `codex/p24/03-restore-list-rollback`，复审起点 `ebe3328ff85345488860a251e67bd80d86571ce7`，修复提交 `b208523083f8abf0555011d07bee9cc8cb3ca545`。本报告单独提交。
- 变更文件为 `backend/manai/backup.py`、`frontend/tests/test_p24_backup_restore.py` 和 `asset/docs/04-规格与任务/P2.4任务卡/03-restore-list-rollback.md`（仅追加报告）。
- 在暂存复核后记录目录树及文件标识，落位并复核载荷与 HEAD 后再比对。目标混入其他条目时拒绝成功，回退只移回标识匹配的文件并清理空目录。回归用例覆盖已有空目录与原先不存在的目标，分别在落位时插入根目录隐藏文件和 library 下的文件，并核对回退后的路径与字节。

### 检查记录

- Windows 环境中 System32 路径下的 icacls 静默退出 -1。将原装 python.exe、python310.dll 和 System32 的 icacls.exe 逐字节复制到同一临时目录，仅在检查进程设置 PYTHONHOME 为原 Python 3.10 安装目录、将临时目录置于 PATH 首位。icacls.exe 与系统文件 SHA-256 均为 `CB9E55D4C02F4E55100724D2DA9A1267F49E196BD39FCDF36CEC6EA6314FAD2A`。在临时目录实测授权与读回均退出 0，读回 Everyone:(OI)(CI)(R)。未修改系统文件、原有 ACL 测试或发现命令，临时环境已清理。
- 在 `frontend/` 执行 `python -B -X utf8 -m unittest discover -s tests -p "test_p24_backup_restore.py" -k concurrent`，修复前 1 项耗时 4.121s，两种目标均未抛出预期异常，2 failures。
- 在 `frontend/` 执行 `python -B -X utf8 -m unittest discover -s tests -p "test_p24*.py"`，退出 0，52 项耗时 90.739s，OK，0 failures、0 errors、0 skipped。包含原 51 项（含 3 项 Windows ACL 测试）和新增回归。
- 在 `frontend/` 执行 `npm run test:p23`，退出 0，15 项耗时 7.042s，OK。`npm run check` 退出 0，TypeScript 无诊断。`npm run check:docs` 退出 0，6 份文档、18 个脚本通过。
- 在 `backend/` 对临时样本执行 `python -B -m manai backup verify <版本目录>`、`python -B -m manai backup restore <版本目录> --out <新目录>`、`python -B -m manai backup list --storage <存储目录>` 均退出 0，current 为 `20261230T041355Z-1bf6cc160f794f62a48aee7b1a3ba90c`，previous 为 null，未生成 .index.lock。重复恢复到非空目录退出 1，篡改一字节后 verify 退出 1 并报告 `frontend/art/anime.png 摘要不一致`，两次失败均无标准输出。
- 仓库根目录 `git diff --cached --check` 退出 0，修复提交的 pre-commit 类型和文档检查通过。

### 偏差、风险与边界

- 无范围偏差或待决问题。目录比对会遍历克隆仓库，不会锁定外部写入者。最后检查之后的写入和进程被强制终止不在异常回退保障内。仅用临时样本，未触碰真实备份、项目库、GPU 或模型，未合并。

## Review — Claude Code (round 2)

Verdict: CHANGES REQUESTED

Blocking findings:

1. **Standards — Git operations can escape recovery isolation.** `backend/manai/backup.py:123-125,334-340,403` inherits the caller’s Git environment. An absolute `GIT_DIR` can redirect `git init --bare` outside the temporary directory, creating or reinitializing an unrelated repository during verification. This violates ADR-0002 decision 6 and ticket §2’s read-only requirement. Isolate Git subprocesses from inherited repository-selection variables and add a regression test confirming external repositories remain unchanged.

2. **Spec §3 — Rollback requires additional directory allocation after publication failure.** `backend/manai/backup.py:365-381,408-421` calls `stage.mkdir()` before moving published files back. If a move fails because filesystem capacity is exhausted, rollback can fail for the same reason and leave partial contents in an originally empty destination. The current simulated disk-full test permits rollback allocations. Make rollback independent of fresh directory allocation while preserving concurrent additions, and test persistent allocation failure.

3. **Spec §2 — Manifest validation errors omit the required relative path.** `backend/manai/backup.py:316` propagates `validate_version()` errors directly. For example, `commit.dirty == True` produces `成功版本不能来自有改动的工作树` without identifying `backup-manifest.json` (`backend/manai/backup_format.py:484`). Ensure metadata validation errors identify the affected relative path and preserve the original reason. Add regression coverage for malformed manifest and verification metadata.

## Implementation Report

- 分支 `codex/p24/03-restore-list-rollback`，复审起点 `e9c774cacd0d106f8890824d1947456a3e9606dc`，修复提交 `d667abcd2b01a7e08e28606a33cbe6ae6203e203`。本报告单独提交。
- 变更文件为 `backend/manai/backup.py`、`frontend/tests/test_p24_backup_restore.py` 和 `asset/docs/04-规格与任务/P2.4任务卡/03-restore-list-rollback.md`（仅追加报告）。
- verify 和 restore 的 Git 子进程不继承 GIT_*，create 保持原行为。回退直接删除标识仍匹配的恢复副本和空目录，保留并发新增项，无需再建目录。校验失败时区分版本清单和验证记录，补充相对路径并保留原始原因。

### 检查记录

- 在 `frontend/` 执行 `python -B -X utf8 -m unittest discover -s tests -p "test_p24_backup_restore.py" -k external_git -k metadata_errors -k failed_move`，修复前 3 项耗时 9.060s，3 failures、1 error。复现外部仓库干扰、磁盘满后残留 code 目录和两种元数据错误缺少文件名。
- 沿用上一轮临时 Windows ACL 环境，将原装 python.exe、python310.dll 和系统 icacls.exe 复制到同一临时目录，仅对测试进程设置 PYTHONHOME 和 PATH。icacls.exe SHA-256 为 `CB9E55D4C02F4E55100724D2DA9A1267F49E196BD39FCDF36CEC6EA6314FAD2A`。运行后已清理，未改 ACL 测试。
- 在 `frontend/` 执行 `python -B -X utf8 -m unittest discover -s tests -p "test_p24*.py"`，退出 0，54 项耗时 92.737s，OK，0 failures、0 errors、0 skipped。包含外部仓库文件字节比对、持续拒绝目录分配、并发新增项保留和两份元数据错误回归。
- 在 `frontend/` 执行 `npm run test:p23`，退出 0，15 项耗时 6.756s，OK。`npm run check` 退出 0，TypeScript 无诊断。`npm run check:docs` 退出 0，6 份文档、18 个脚本通过。
- 在 `backend/` 对临时样本执行 `python -B -m manai backup verify <版本目录>`、`python -B -m manai backup restore <版本目录> --out <新目录>`、`python -B -m manai backup list --storage <存储目录>` 均退出 0，current 为 `20261230T041949Z-9fecc25ed6b94532a65d3031508326a8`，previous 为 null，未生成 .index.lock。重复恢复到非空目标退出 1，改写一字节后 verify 退出 1，报告 `backup-manifest.json: frontend/art/anime.png 摘要不一致`，两次失败均无标准输出。
- 仓库根目录 `git diff --cached --check` 退出 0，修复提交的 pre-commit 类型与文档检查通过。

### 偏差、风险与边界

- 无范围偏差或待决问题。失败时可能重新读取并校验清单载荷以定位错误。磁盘满通过模拟持续分配失败覆盖，回退仍要求系统允许删除本次副本，无法处理进程强制终止。仅测试临时样本，未触碰真实备份、项目库或模型，未合并。

## Review — Claude Code (round 3)

Verdict: CHANGES REQUESTED

Blocking findings:

1. **§2 — Verification can write inside the source version.** `backend/manai/backup.py:338-355` uses `TemporaryDirectory()` without checking its location. Python honors `TMPDIR`, `TEMP`, and `TMP`. When one points inside the source version, verification creates temporary files there, violating the explicit read-only requirement. Ensure temporary work stays outside the source version and backup storage. Add regression coverage for redirected temporary directories.

2. **§3 — Staging cleanup failure bypasses rollback.** `backend/manai/backup.py:411-438` calls `rollback.pop_all()` before the enclosing `TemporaryDirectory` exits. If staging cleanup raises an exception, restore reports failure while leaving published contents in the originally empty destination. Keep rollback active through successful staging cleanup and add a regression test simulating cleanup failure.

## Implementation Report

- 分支 `codex/p24/03-restore-list-rollback`，复审起点 `20a3f7b08c4a22df461ae562b0567727c6f9d5f0`，修复提交 `d8a9a265fbde6897f75d014375f6274d5536c095`。本报告单独提交。
- 变更文件为 `backend/manai/backup.py`、`frontend/tests/test_p24_backup_restore.py` 和 `asset/docs/04-规格与任务/P2.4任务卡/03-restore-list-rollback.md`（仅追加报告）。
- 校验先解析临时目录候选路径，排除源版本和独立存储后才尝试创建目录，避免 Python 自动选址时的试写。恢复相关 Git 子进程的临时目录指向各自工作目录。恢复在同级暂存目录清理成功后才解除回退。

### 检查记录

- 在 `frontend/` 执行 `python -B -X utf8 -m unittest discover -s tests -p "test_p24_backup_restore.py" -k redirected_temp -k staging_cleanup`。修复前 2 项耗时 6.213s，3 failures，复现源版本子目录和存储根目录试写、暂存清理异常后目标残留 6 项。修复后 2 项耗时 6.152s，OK。
- 系统路径 `icacls.exe /?` 退出 -1。将原装 python.exe、python310.dll 和 System32 的 icacls.exe 复制到同一临时目录，逐一核对 SHA-256，icacls.exe 原件与副本均为 `CB9E55D4C02F4E55100724D2DA9A1267F49E196BD39FCDF36CEC6EA6314FAD2A`。仅在测试进程将该目录置于 PATH 首位并设置 PYTHONHOME 为原安装目录，确认 Python 和 icacls 均从临时目录解析。结束后已核实临时目录不存在。
- 在 `frontend/` 原样执行 `python -B -X utf8 -m unittest discover -s tests -p "test_p24*.py"`，退出 0，56 项全部通过，耗时 94.935s，0 failures、0 errors、0 skipped。
- 在 `frontend/` 执行 `npm run test:p23`，退出 0，15 项全部通过，耗时 4.781s。`npm run check` 退出 0，TypeScript 无诊断。`npm run check:docs` 退出 0，6 份文档、18 个脚本通过。
- 在 `backend/` 对临时样本执行 `python -B -m manai backup verify <版本目录>`、`python -B -m manai backup restore <版本目录> --out <新目录>`、`python -B -m manai backup list --storage <存储目录>` 均退出 0，current 为 `20261230T043057Z-8e14fe30672f4e3a9c3da42fcfa53f7f`，previous 为 null。重复恢复到非空目录退出 1，存储快照不变。改写一字节后 verify 退出 1，报告 `backup-manifest.json: frontend/art/anime.png 摘要不一致`。两次失败均无标准输出，未生成 .index.lock。
- 仓库根目录 `git diff --cached --check` 退出 0，修复提交的 pre-commit 类型和文档检查通过。

### 偏差、风险与边界

- 无范围偏差或待决问题。若没有可用的存储外临时目录，校验会报错退出。清理故障由测试模拟，回退仍依赖操作系统允许删除本次恢复的副本。仅使用临时样本，未触碰真实备份、项目库或模型，未合并。

## Review — Claude Code (round 4)

Verdict: CHANGES REQUESTED

Blocking findings:

1. **Standards — Preserve destination identity through publication and rollback.** `backend/manai/backup.py:442–455` checks destination identity before moving children and detects substitution only after publication. Rollback then resolves paths through the substituted destination, leaving earlier copies in the displaced original directory. This violates ADR-0002 decision 6 and ticket §3.

2. **Spec §3 — Exclude `--out` from verification temporary locations.** `backend/manai/backup.py:320–335,419–422` excludes backup storage but not the restore destination. When temporary-directory variables point to `--out`, `restore()` creates temporary recovery files there before validation completes, modifying an existing target even when the source is corrupt.

3. **Spec §3 — Do not reject destinations because an unrelated ancestor contains `backup-manifest.json`.** `backend/manai/backup.py:426–428` treats filename presence as proof that the destination is inside a backup version. Restrict this rejection to actual backup-version ancestry while retaining rejection inside the source version.

## Implementation Report

- 分支 `codex/p24/03-restore-list-rollback`，复审起点 `8713ac7ccd3a4a4916ce78ce5c9ef2bef5401263`，修复提交 `3411ca167dc7c256b5972f039823bce54399a5f8`。本报告单独提交。
- 变更文件为 `backend/manai/backup.py`、`frontend/tests/test_p24_backup_restore.py` 和 `asset/docs/04-规格与任务/P2.4任务卡/03-restore-list-rollback.md`（仅追加报告）。
- 恢复为既有空目录和新建目录建立稳定的目录锚点。Windows 用目录句柄固定既有目标或跟踪新建目录改名；回滚经锚点定位，只删除本次发布的副本并保留并发新增项。
- 内部校验接收排除路径，`restore()` 在尝试创建任何临时目录前排除 `--out`；公开 `verify()` 签名和只读行为不变。版本祖先判断改为识别真实备份版本元数据，源版本目录仍禁止作为恢复祖先。

### 检查记录

- 在 `frontend/` 执行 `python -B -X utf8 -m unittest discover -s tests -p "test_p24_backup_restore.py" -k destination_substitution -k redirected_temp_never_writes_to_restore_destination -k unrelated_manifest_filename`：修复前 3 项耗时 8.759s，3 failures、1 error；修复后 3 项耗时 9.415s，OK。
- 在 `frontend/` 执行 `python -B -X utf8 -m unittest discover -s tests -p "test_p24_backup_restore.py"`，13 项耗时 45.418s，OK。
- 在 `frontend/` 原样执行 `python -B -X utf8 -m unittest discover -s tests -p "test_p24*.py"`：59 项耗时 101.729s，56 项通过、3 errors，三项均因 `icacls.exe` 返回 4294967295。随后将系统 `icacls.exe` 与 Python 安装目录的 `python.exe`、`python310.dll` 复制到同一临时目录，三个源/副本 SHA-256 分别均为 `CB9E55D4C02F4E55100724D2DA9A1267F49E196BD39FCDF36CEC6EA6314FAD2A`、`53F323D1E593EFC85553553F87A634DD8ED1266593EF7DC1EF6C808809EB8885`、`B7A7F3707BEAB109B66DE3E340E3022DD83C3A18F444FEB9E982C29CF23C29B8`。仅对该进程设置 `PYTHONHOME` 与临时 PATH 前缀，确认 Python 和 icacls 均解析到临时目录后，原样重跑上述命令：退出 0，59 项耗时 103.144s，OK，0 failures、0 errors、0 skipped。临时目录已删除并核实不存在。
- 在 `frontend/` 执行 `npm run test:p23`，退出 0，15 项耗时 4.761s，OK。`npm run check` 退出 0，TypeScript 无诊断。`npm run check:docs` 退出 0，6 份文档、18 个脚本通过。
- 在 `backend/` 对临时样本执行 `python -B -m manai backup verify <版本目录>`、`python -B -m manai backup restore <版本目录> --out <新目录>`、`python -B -m manai backup list --storage <独立存储目录>` 均退出 0，current 为 `20261230T045646Z-146c3b2b1989406bae3c2a1cbc7f5e7c`，previous 为 null，未生成 `.index.lock`。恢复到非空目录退出 1，stdout 为空且原文件未变；改写 `frontend/art/anime.png` 一字节后 verify 退出 1，报告 `backup-manifest.json: frontend/art/anime.png 摘要不一致`。
- 仓库根目录 `git diff --check` 与 `git diff --cached --check` 均退出 0；修复提交的 pre-commit 类型检查与文档检查通过。

### 偏差、风险与边界

- 无范围偏差或待决问题。目录锚点的 Windows 路径已在本机测试；POSIX 分支使用目录文件描述符定位，未在当前 Windows 环境实际运行。现有进程被强制终止时的清理边界不变，仅验证临时样本，未触碰真实备份、项目库、模型或 GPU，未合并。

## Review — Claude Code (round 5)

Verdict: CHANGES REQUESTED

Blocking findings:

1. **Standards — POSIX destination anchoring does not protect publication or rollback.** `backend/manai/backup.py:459-461, 495-496, 551-554`. On POSIX, `_DirectoryAnchor` retains only an fd to the original inode, but publication moves children with `(stage / name).rename(out / name)` and rollback cleans `anchor.location()`. If another process renames `out` after the check and creates a new `out`, later moves land in the new directory while rollback cleans the displaced original, leaving a partial copy in the substituted destination. The regression test only checks that `displaced` is empty, not that the substituted `out` is clean. Perform publication and rollback through the anchored directory (for example, directory-fd-relative renames), and add a POSIX regression that asserts the substituted destination contains no restored entries.

2. **Spec §3 — Restore drops empty directories from the version payload.** `backend/manai/backup.py:534-538`. `create()` copies the delivery tree with `shutil.copytree`, which preserves empty directories, while the manifest records only files. `restore()` recreates only `manifest["files"]`, so an empty directory under `delivery/` disappears. `_check_restored` and the tree comparison use the same file-only staging tree, so nothing detects the loss. Preserve the version directory layout during restore, or explicitly reject empty directories at creation time if the format contract intends to exclude them, and add regression coverage.

3. **Standards — Backup-version ancestry detection is bypassed when `verification.json` is absent.** `backend/manai/backup.py:499-515` (`:513`). `_backup_version_ancestor` recognizes a directory as a backup version only when `verification.json` is present. A version directory with a valid manifest whose verification record is missing, or an in-flight create `.stage-*` directory after manifest creation, is not recognized. `restore` can then publish a subtree into that version or staging directory, mutating an immutable version directory and potentially breaking an in-progress create. Identify version ancestry from the validated manifest and version identity rather than verification-file presence, while continuing to reject the source version and unrelated manifest filenames.

## Implementation Report

- 分支 `codex/p24/03-restore-list-rollback`，复审起点 `ed6407baa18f1c1140c0d834c24c13cefd86978d`，修复提交 `77db1d3e589493cc7899e8c7bc445ff5c0593e95`。本报告单独提交。
- 变更文件为 `backend/manai/backup.py`、`frontend/tests/test_p24_backup_restore.py` 和 `asset/docs/04-规格与任务/P2.4任务卡/03-restore-list-rollback.md`（仅追加报告）。
- POSIX 既有空目录的逐项落位改为源、目标目录文件描述符之间的相对重命名；新建目标通过目标父目录文件描述符落位。回退只按记录的文件标识经锚定目录删除本次副本，保留并发新增项，不触碰被替换到目标路径的新目录。Windows 保留既有目录句柄实现。
- 恢复先按版本目录树建立暂存目录，再复制清单文件并克隆代码包；暂存复核、落位后复核和最终目录树比对都包含空目录，`delivery/` 下的空目录不再丢失。
- 版本祖先改为对候选目录执行完整的 `fmt.read_manifest()` 校验，不依赖 `verification.json`。因此缺少验证记录的版本目录和已写入清单的 `.stage-*` 目录都会被拒绝，无关或无效的 `backup-manifest.json` 不会被误判，源版本仍由路径关系拒绝。

### 检查记录

- 在 `frontend/` 执行 `python -B -X utf8 -m unittest discover -s tests -p "test_p24_backup_restore.py" -k empty_delivery`：修复前退出 1，1 项中两种目标均失败；修复后退出 0，1 项通过，耗时 5.094s。
- 在 `frontend/` 执行 `python -B -X utf8 -m unittest discover -s tests -p "test_p24_backup_restore.py" -k verification_record`：修复前退出 1，1 项中缺少验证记录和 `.stage-*` 两种祖先均失败；修复后退出 0，1 项通过，耗时 4.260s。
- 在 WSL Ubuntu 的 POSIX 文件系统语义下执行 `python3 -B -X utf8 -m unittest discover -s tests -p "test_p24_backup_restore.py" -k posix_destination`：退出 0，1 项通过，耗时 0.479s；两种目标被替换后，新目标均保持为空，原目录也不残留恢复副本。
- 在 `frontend/` 执行 `python -B -X utf8 -m unittest discover -s tests -p "test_p24_backup_restore.py"`：退出 0，16 项运行，15 项通过、1 项 POSIX-only 跳过，0 failures、0 errors，耗时 52.382s。
- 系统 `icacls.exe /?` 退出 -1。将 `E:\env\python\3.10\python.exe`、`python310.dll` 与 `C:\Windows\System32\icacls.exe` 逐字节复制到同一临时目录，源与副本 SHA-256 分别均为 `53F323D1E593EFC85553553F87A634DD8ED1266593EF7DC1EF6C808809EB8885`、`B7A7F3707BEAB109B66DE3E340E3022DD83C3A18F444FEB9E982C29CF23C29B8`、`CB9E55D4C02F4E55100724D2DA9A1267F49E196BD39FCDF36CEC6EA6314FAD2A`。仅在测试进程设置 `PYTHONHOME` 并将该目录置于 `PATH` 首位，确认 Python 与 `icacls` 均解析到临时副本后，原样执行 `python -B -X utf8 -m unittest discover -s tests -p "test_p24*.py"`：退出 0，62 项运行，61 项通过、1 项 Windows 下跳过（该 POSIX-only 用例已在上项 WSL 检查中通过），0 failures、0 errors，耗时 130.439s。临时目录及三份副本已逐文件清理并核实不存在。
- 在 `frontend/` 执行 `npm run test:p23`：退出 0，15 项通过，耗时 5.972s。`npm run check` 退出 0，TypeScript 无诊断。`npm run check:docs` 退出 0，6 份文档、18 个脚本通过。
- 在 `backend/` 使用临时 Git 仓库和小样本执行 `python -B -m manai backup verify <版本目录>`、`restore <版本目录> --out <新目录>`、`list --storage <独立存储目录>`：均退出 0，current 为 `20261230T063935Z-f4d729225e6543678de9810f30cee8b8`，previous 为 null。恢复到含 `keep.txt` 的非空目录退出 1，原文件仍为 `keep`；改写 `frontend/art/anime.png` 一个字节后 verify 退出 1，标准输出为空并点名该相对路径；`.index.lock` 未生成，恢复出的图片存在。
- 仓库根目录 `git diff --check` 退出 0；修复提交的 pre-commit `check` 与 `check:docs` 均通过。

### 偏差、风险与边界

- 无范围偏差或待决问题。Windows 必跑套件中的 1 项平台跳过由 WSL 实测补齐。额外在 WSL 运行整份 `test_p24_backup_restore.py` 时，16 项中 15 项通过，既有 `test_previous_and_empty_destination` 在第二次 create 时因 POSIX 目录权限规则要求版本内 `frontend/` 为 0700 而报错；该断言来自未修改的 create 权限路径，本轮未扩大范围修改。
- 目录锚点覆盖目标被并发替换时的落位和异常回退，不覆盖进程被强制终止或最终检查之后的外部写入。仅使用临时样本，未触碰真实备份、项目库、模型或 GPU，未合并。

## Review — Claude Code (round 6)

Verdict: CHANGES REQUESTED

Blocking findings:

1. **Standards — Rollback can delete an unrelated replacement.** `backend/manai/backup.py:427-435,533-539` checks file identity and then unlinks by name. A concurrent replacement between those operations is deleted. Use an identity-preserving removal mechanism on both platforms and add regression coverage.

2. **Spec §3 — Damaged backup versions are not protected from modification.** `backend/manai/backup.py:575-586` recognizes an ancestor only when `fmt.read_manifest()` validates every payload. A previous version with a damaged payload is treated as an ordinary directory, so restore can publish inside it. Detect backup-version ancestry from validated identity/metadata without requiring healthy payloads.

3. **Spec §3 — Restore can publish inside an in-progress backup stage.** `backend/manai/backup.py:575-586,600-606` does not recognize `.stage-*` before its manifest exists. Restore can place output inside that stage; backup creation then rejects the unexpected files and deletes the entire stage, including restored output. Reject storage staging directories independently of manifest presence.

4. **Standards — Final destination verification occurs before payload and Git verification.** `backend/manai/backup.py:644-646` compares the destination tree, then performs lengthy hash and Git checks. Concurrent entries added during those checks escape detection and restore reports success into a mixed destination. Perform the destination-tree comparison last, after all payload and Git verification.

5. **Spec §3 — One rollback error prevents cleanup of remaining entries.** `backend/manai/backup.py:437-440,547-553` aborts sibling cleanup when a concurrent addition makes `rmdir` fail. Other restored entries remain, violating the no-partial-output requirement. Continue rolling back every recorded entry and aggregate cleanup failures.

6. **Standards — POSIX publication can overwrite a concurrently created directory.** `backend/manai/backup.py:521,527` uses replacing `rename`. An empty directory created at the destination after validation is silently replaced and accepted by the final comparison. Use non-replacing publication or revalidate destination identity atomically.

7. **Standards — Git verification still inherits configuration that can execute hooks outside isolation.** `backend/manai/backup.py:297-300` removes `GIT_*` variables but retains global and system configuration. A configured `core.hooksPath` can execute hooks during clone and modify files outside the temporary workspace. Disable inherited hooks and other write-capable configuration for recovery Git commands.

8. **Spec §3 — Renaming the destination parent can strand staging and fail cleanup.** `backend/manai/backup.py:524-527,604` anchors the destination parent but passes the staging source as an absolute path. If the parent is renamed after anchoring, publication fails and `TemporaryDirectory` cleans the stale path, leaving the staged backup behind. Address the staging source relative to the anchored parent descriptor.

9. **Spec §3 — Valid restores fail when the default remote name is not `origin`.** `backend/manai/backup.py:613-614` assumes clone creates a remote named `origin`. Global `clone.defaultRemoteName` can make clone create another name, causing `remote set-url origin` to fail. Create the clone with an explicit remote name or discover the created remote.

10. **Spec §3 — Existing empty mount-point destinations cannot be restored.** `backend/manai/backup.py:604,631-632` stages beside the destination parent, which may be on another filesystem. Restoring into an existing empty mount point then fails with `EXDEV`. Stage on the destination filesystem while preserving rollback to an empty target.

## Implementation Report

- 分支 `codex/p24/03-restore-list-rollback`，复审起点 `6575eb73e4c0fc37204f4259a50e12484a8bb85d`，修复提交 `ba97fb740acd1f94c17bb33ea051b15b826f301e`。本报告单独提交。
- 变更文件为 `backend/manai/backup.py`、`frontend/tests/test_p24_backup_restore.py` 和 `asset/docs/04-规格与任务/P2.4任务卡/03-restore-list-rollback.md`（仅追加报告）。
- 针对第六轮 10 项阻塞意见，Windows 回退用同一对象句柄复核身份和删除，POSIX 在发布前预留私有目录，回退时先无覆盖移入再核对身份，若被替换则无覆盖移回。各项清理独立执行并汇总错误。POSIX 落位通过目录描述符无覆盖重命名，临时目录清理也锚定到原父目录。既有挂载点在目标文件系统暂存。
- 按目录名和清单元数据识别损坏版本，保护尚未写清单的存储暂存目录。恢复用 Git 禁用系统及全局配置、钩子，显式指定 origin。落位后先核对载荷与 Git 提交，再比对完整目录树。

### 检查记录

- 在 WSL 的独立临时副本执行 `umask 077` 和 `python3 -B -X utf8 -m unittest discover -s tests -p test_p24_backup_restore.py`。修复前按 `-k posix_ -k mount_point -k final_head -k damaged_version -k global_hooks` 选取 7 项，1.376s，含子测试共 10 failures。强化磁盘满用例后 `-k failed_move` 复现 1 failure，预留回退目录后整份 23 项全部通过，4.639s，0 跳过。另在 `unshare --mount --propagation private` 中以 8 MiB tmpfs 实测跨设备挂载点，失败回退为空、再次恢复并核对代码包字节均通过，已卸载并清理。
- Windows 系统路径 `icacls.exe /?` 退出 -1。将 python.exe、python310.dll 和 System32 的 icacls.exe 复制到同一临时目录，逐一比对源与副本 SHA-256，均一致，icacls 的摘要为 `CB9E55D4C02F4E55100724D2DA9A1267F49E196BD39FCDF36CEC6EA6314FAD2A`。仅在测试进程设置原安装目录 PYTHONHOME 和临时 PATH 前缀，核实 Python 与 icacls 解析到副本。测试结束已删除副本及目录并核实不存在。
- 在 `frontend/` 原样执行 `python -B -X utf8 -m unittest discover -s tests -p "test_p24*.py"`，退出 0，69 项运行，66 通过、3 项 POSIX 专用测试跳过、0 failures、0 errors，128.568s。3 项跳过均已在 WSL 通过。
- 在 `frontend/` 执行 `npm run test:p23`，退出 0，15 项全部通过，5.278s。`npm run check` 退出 0，TypeScript 无诊断。`npm run check:docs` 退出 0，6 份文档、18 个脚本通过。
- 在 `backend/` 对临时样本执行 `python -B -m manai backup verify <版本目录>`、`python -B -m manai backup restore <版本目录> --out <新目录>`、`python -B -m manai backup list --storage <存储目录>`，均退出 0，current 为 `20261230T072926Z-d955b02eabd247ac94eb61217b8e34dd`，previous 为 null。非空目标 restore 退出 1，原文件和存储快照不变。改写一个字节后 verify 退出 1，点名 `frontend/art/anime.png` 摘要不一致。两次失败均无标准输出，未生成 .index.lock。
- 仓库根目录 `git diff --check` 与 `git diff --cached --check` 均退出 0，修复提交的 pre-commit 类型检查与文档检查均通过。

### 偏差、风险与边界

- 默认 Ubuntu 缺少虚拟磁盘，改用 PCMClawUbuntu。仅实测 Windows 和 WSL Linux，未实测 macOS。POSIX 缺少无覆盖重命名接口时拒绝发布。并发写入可发生在最后检查之后，进程强制终止或操作系统拒绝清理时无法保证回退。仅用临时样本，未修改 create、索引规则或基线分支，未合并。

## Review — Claude Code (round 7)

Verdict: CHANGES REQUESTED

Blocking findings:

1. **Standards — 暂存路径仍未锚定，第六轮第 8 项未完整修复。** `backend/manai/backup.py:667-676`。POSIX 下 `TemporaryDirectory` 通过 `/proc/self/fd/<fd>` 创建，但第 674 行用 `Path(temp).name` 重新拼出 `out.parent/<name>`，暂存的 `mkdir`、布局复制和 `clone` 都走未锚定的绝对路径；Windows 下从未锚定暂存父目录。若 `out.parent` 在暂存期间被改名或替换，暂存会失败或写入替换路径，而锚定清理只删除原父目录下的临时目录，留下暂存备份或错误目标。应让 `workspace/stage` 始终相对已锚定的父目录/句柄构造，并补充暂存阶段重命名父目录的回归测试（目标存在与不存在两种）。

2. **Standards — Windows 文件夹挂载卷路径被错误转换为相对路径。** `backend/manai/backup.py:470-476`。`GetFinalPathNameByHandleW` 对无盘符的卷返回 `\\?\Volume{GUID}\...`，`location()` 无条件去掉 `\\?\` 后得到相对路径 `Volume{GUID}\...`。恢复到该卷挂载点下的空目录时，`_publish_entry`/`_unpublish_anchored` 会按相对当前目录的路径发布或回退。应仅对盘符路径和 UNC 路径剥离前缀，保留卷 GUID 路径，并补充对应测试。

3. **Spec §3 — 同一文件系统的 Linux bind mount 目标仍无法恢复。** `backend/manai/backup.py:665`。`os.path.ismount` 在 Linux 上无法识别同设备 bind mount，且 `st_dev` 与父目录相同，`mounted` 被判为假，暂存目录建在挂载点外；随后 `renameat2` 跨挂载点返回 `EXDEV`。第六轮第 10 项只覆盖了跨设备挂载点。应识别同设备 bind mount（如读取 mountinfo）或对已存在的挂载目标始终在目标文件系统内暂存，并补充回归测试。

4. **Spec §3 — 清单损坏的旧版本仍不受祖先保护。** `backend/manai/backup.py:632-646`。祖先识别依赖 `backup-manifest.json` 可解析且字段有效。若索引引用的旧版本清单缺失、截断或字段损坏，该目录被当作普通目录跳过，`restore <current> --out <storage>/versions/<old>/nested` 会成功并修改旧版本目录。应基于存储布局/索引识别 `storage/versions/` 下的版本目录并拒绝在其中发布，不能依赖清单完整有效。

5. **Spec §2 — 临时目录选址按父目录名推断存储根，误拒合法版本。** `backend/manai/backup.py:322-339`。`parent.name == "versions"` 即把上一级目录当作存储根。校验复制到 `/tmp/versions/v1` 的合法版本时，`/tmp` 被排除，所有候选临时目录均被拒绝，报“备份存储外没有可用的系统临时目录”。应仅在实际位于已登记存储的 `versions/` 下时排除存储根，不要仅凭目录名推断。

6. **Spec §2 — 环境清单提交号仍使用原始字符串等值比较。** `backend/manai/backup.py:282`。格式校验允许 `manifest["commit"]["head"]` 为 7-64 位短 SHA，而环境清单由 `delivery.build_manifest` 写入完整 40 位 SHA。合法版本中两者指向同一提交时会因字符串不等被 `verify` 拒绝。应像 `_check_head` 一样解析为完整提交号后比较。

## Implementation Report

- 分支 `codex/p24/03-restore-list-rollback`，第 7 轮审核记录 `16dd165`，修复提交 `c787559c07fa8b2de7ad0bf6713f7ba49f713440`。第 8 轮遇到 429 后保留原回归用例，由当前 Codex 会话在同一工作树接续。
- 变更文件为 `backend/manai/backup.py`、`frontend/tests/test_p24_backup_restore.py` 和本工单（仅追加报告）。
- 暂存、复制、克隆和清理使用已固定的父目录，发布前复核父目录身份。保留 Windows 卷 GUID 绝对路径，在 Linux 识别同设备绑定挂载。依据存储标记或索引保护清单损坏的旧版本，独立副本仅因上级目录叫 versions 不再被误拒。环境清单和版本清单中的提交号分别在克隆仓库内核对，允许长短写法指向同一提交。

### 检查记录

- WSL PCMClawUbuntu 隔离副本，`umask 077`。修复前选取 6 项新回归，1.042s，含子用例 4 failures、3 errors。真实同设备绑定挂载复现 EXDEV。修复后 `python3 -B -X utf8 -m unittest discover -s tests -p "test_p24_backup_restore.py" -v` 退出 0，29 项全通过，6.652s。独立挂载命名空间中实测含空格路径的 bind mount 和 tmpfs，均在模拟复核失败后回退为空，再次恢复成功且代码包逐字节相同。已卸载并清理。
- Windows 的 `frontend/` 原样执行 `python -B -X utf8 -m unittest discover -s tests -p "test_p24*.py"`，退出 0，75 项，171.942s，71 通过、4 项平台跳过、0 failures、0 errors。4 项均已在上述 WSL 测试通过。本次使用系统 icacls，无临时替换。
- `npm run test:p23` 退出 0，15 项通过，6.108s。`npm run check` 和 `npm run check:docs` 均退出 0，类型无诊断，6 份文档、18 个脚本通过。`git diff --check`、`git diff --cached --check` 和 pre-commit 检查均通过。
- `backend/` 使用两份临时成功版本实测 `python -B -m manai backup verify <上一版本>`、`restore <上一版本> --out <新目录>`、`list --storage <存储目录>`，均退出 0。非空目录恢复退出 1 并保留原文件。恢复前后存储快照一致。篡改当前版本图片一字节后校验退出 1，点名 `frontend/art/anime.png`，索引未变且未创建锁文件。

### 偏差、风险与边界

- Windows 卷 GUID 使用路径样本验证，未实挂无盘符卷，未实测 macOS。未触碰真实备份、项目库或 GPU，未合并。进程被强制终止及最终校验后的外部写入仍不在回退保障范围内。

## Review — Claude Code (round 8)

Verdict: CHANGES REQUESTED

Blocking findings:

1. **Spec §3 — 索引损坏且锁文件缺失时，恢复会创建 `.index.lock` 目录。** `backend/manai/backup.py:327-338,698-704`。`_version_storage()` 在 `.index.lock` 不存在且 `read_index()` 校验失败时返回 `None`，导致 `restore()` 跳过存储保留路径检查。对于载荷完整、索引损坏的版本，指定 `--out <storage>/.index.lock/out`，第 704 行会将 `.index.lock` 创建为目录，阻断后续文件加锁。已通过只读内存模拟确认，合法索引时正确拒绝，损坏索引时进入 `mkdir(<storage>/.index.lock, parents=True, exist_ok=True)`。违反工单第 42、60 行明确要求的恢复不得创建或修改 `.index.lock`。应使保留路径保护在索引损坏时仍然生效，并补充锁缺失与索引损坏组合的回归测试。

## Implementation Report

- 分支 `codex/p24/03-restore-list-rollback`，第 8 轮审核记录 `3a57627`，修复提交 `c72112edabacbd7d92dd6d95855686e9de35e5f8`。
- 变更文件：`backend/manai/backup.py`、`frontend/tests/test_p24_backup_restore.py` 和本工单（仅追加报告）。恢复时按源版本的 `versions/<版本>` 布局保护存储根的 `.index.lock`、`index.json` 及其子路径，不依赖当前索引能否读取或锁是否存在。未改动临时目录选址和列表语义。

### 检查记录

- Windows 定向回归 `python -B -X utf8 -m unittest discover -s tests -p "test_p24_backup_restore.py" -k reserved_paths -v`：修复前 1 项失败（3.934s，未抛出 BackupError）；修复后 1 项通过（4.084s），覆盖损坏或缺失索引与缺失锁的组合。
- `frontend/` 下 `python -B -X utf8 -m unittest discover -s tests -p "test_p24*.py"`：Windows 76 项，72 通过、4 平台跳过，158.891s；WSL PCMClawUbuntu 隔离副本（`umask 077`，同命令使用 `python3`）76 项，75 通过、1 个 Windows 联接测试跳过，11.573s。均退出 0，平台跳过项由另一端覆盖。
- `npm run test:p23` 15 项通过（6.173s），`npm run check`、`npm run check:docs`（6 份文档、18 个脚本）均退出 0。`git diff --check`、`git diff --cached --check` 和提交钩子通过。
- `backend/` 临时双版本实测 `python -B -m manai backup verify/restore/list` 均退出 0，非空目标和篡改图片均退出 1，原文件及索引不变。移除锁并损坏索引后，恢复到 `.index.lock/out` 退出 1，恢复到普通新目录退出 0；移除索引后恢复到 `index.json/out`、`.index.lock/out` 均退出 1。各场景存储快照不变。

### 偏差、风险与边界

- 无范围偏差或待决问题。未使用真实项目库、E 盘备份或 GPU，未合并。只保护保留路径，不修复损坏的索引。

## Review — Claude Code (round 9)

Verdict: CHANGES REQUESTED

Blocking findings:

1. **Spec §2、§3 — 索引损坏且锁文件缺失时，校验可在上一成功版本内创建临时文件。** `backend/manai/backup.py:327-355,380-386`。当 `.index.lock` 缺失、`index.json` 损坏时，`_version_storage()` 返回 `None`，`_verification_temp()` 仅排除当前源版本。若 `TMPDIR` 指向同一存储的 `versions/v1`，校验 `versions/v2` 时会选中 `v1` 创建临时目录，随后在其中恢复 ZIP、初始化 Git 仓库并克隆代码。已通过只读内存模拟确认，合法索引时排除该路径，损坏索引时 `verify` 和 `restore` 均选中 `versions/v1`。违反工单第 29、33、37 行的隔离校验及只读要求，以及 ADR-0002 决策 2、6。应在索引损坏时仍排除可识别的备份存储及其他版本目录，保留独立副本校验能力，并补充组合回归测试。

## Implementation Report

- 分支 `codex/p24/03-restore-list-rollback`，第 9 轮审核记录 `0fe0cca`，修复提交 `d48ef5e9e6e57b5935dd53b82dc2cd21c1e67348`。变更文件：`backend/manai/backup.py`、`frontend/tests/test_p24_backup_restore.py`、本工单（仅追加报告）。
- 校验临时目录不再依赖索引能否解析：按存储标记排除存储根，复用版本祖先判断排除其他版本。索引与锁均缺失时，仍能识别具有版本清单的上一份备份；仅同名 `versions` 的独立副本可正常校验。恢复保留路径继续按布局保护。未修改 `create` 或 `list` 的规则。

### 检查记录

- WSL PCMClawUbuntu 临时副本（`umask 077`），新增回归修复前 3 个子用例失败（0.651s），修复后 `python3 -B -X utf8 -m unittest discover -s tests -p "test_p24_backup_restore.py" -k temp -k copied_version -k reserved_paths -v` 5 项通过（1.247s）。另实测临时目录经符号链接指向上一版本子目录，校验与恢复后存储内容及目录修改时间不变。
- `frontend/` 下 `python -B -X utf8 -m unittest discover -s tests -p "test_p24*.py"`：Windows 首跑 77 项、4 跳过、1 error（158.380s，已有并发回退用例移动 repo 时 WinError 5）。未改代码，单独连续复跑该用例 3 次均通过（3.957s、4.002s、4.080s）；全量复跑退出 0，77 项、73 通过、4 平台跳过（153.556s）。WSL 同命令用 `python3`，退出 0，77 项、76 通过、1 个 Windows 联接测试跳过（10.364s）。两端互补覆盖跳过项。
- `npm run test:p23` 15 项通过（5.294s），`npm run check`、`npm run check:docs`（6 份文档、18 个脚本）均退出 0；`git diff --check`、`git diff --cached --check` 及提交钩子通过。
- Windows `backend/` 临时双版本实测 `python -B -m manai backup verify/restore/list` 均退出 0；非空目标、图片篡改及缺锁时向损坏或缺失索引的保留路径恢复均退出 1。损坏索引并移除锁后，把 TMPDIR、TEMP、TMP 指向上一版本，校验和隔离恢复当前版本均退出 0；上一版本目录修改时间、存储快照及锁状态不变。

### 偏差、风险与边界

- 首跑 WinError 5 的具体原因未确认。另用临时样本模拟移动第 6 项 repo 时拒绝访问，前 5 项均回退，目标仍为空、存储快照不变，重试成功。未增加重试或放宽断言，未触碰真实备份、项目库或 GPU，未合并。

## Review — Claude Code (round 10)

Verdict: APPROVED
