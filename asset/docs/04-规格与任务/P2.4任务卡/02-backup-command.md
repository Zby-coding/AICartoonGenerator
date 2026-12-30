# 02 · 完整备份命令

**What to build**　让操作者用一条本地命令把项目库、P2.3 交付包、代码提交、环境清单和四张图打包为成功版本。

**Blocked by**　01

**Status:** ready-for-agent

**定稿依据**　P2.4 §4.2～§4.4、§4.6

## 验收标准

- [ ] `python -m manai backup create --library <项目库.zip> --delivery <交付目录> --storage <独立存储目录>` 在 `backend/` 下可执行。
- [ ] 创建前检查项目库 ZIP、交付目录及其 `manifest.json`、已跟踪工作树、存储位置和目录权限；条件不满足时在晋升前失败并给出可定位原因。
- [ ] 项目库 ZIP 与 P2.3 交付包原样复制，不去重、不改写；生成包含当前提交及必要历史的 Git bundle，并记录提交号、分支、远端和工作树状态。
- [ ] 复用 P2.3 交付清单代码生成环境清单，复制 `anime`、`cards`、`film`、`keyart` 四张前端图；不复制模型权重，不读取浏览器凭据。
- [ ] 先写入存储内暂存目录，完成清单与摘要校验，并在临时目录做一次隔离恢复冒烟；全部通过后才原子晋升版本并更新当前/上一成功版本。
- [ ] 任一步失败时不登记成功版本、不改变当前/上一成功版本、不删除任何已有版本；磁盘不足或复制失败时明确报错。
- [ ] 存储目录位于仓库内或权限不满足时拒绝创建；Windows 目录 ACL 仅允许当前用户访问。
- [ ] 测试覆盖小样本打包、脏工作树拒绝、仓库内存储拒绝、缺失交付文件、权限失败和失败后指针不变。

## Comments

## Implementation Report

- 分支 `codex/p24/02-backup-command`，基线 `68ae7cbf50c31b0284ef4a1ef9b2d611dbd3e208`，实现提交 `0196e9a50aeee6ac6faafcef7e4a5fc14a689ddc`。本报告单独提交。
- 变更文件为 `backend/manai/__main__.py`（命令参数与分派）、`backend/manai/backup.py`（预检、打包、隔离恢复与晋升）、`frontend/tests/test_p24_backup_create.py`（9 项测试）和本卡 `asset/docs/04-规格与任务/P2.4任务卡/02-backup-command.md`（仅追加报告）。
- 在存储内暂存并重新读取清单校验摘要，复制到隔离目录后复验、调用工作台归档恢复逻辑、克隆 Git bundle 并核对 HEAD。全部通过才写验证记录、重命名版本目录并原子更新索引。测试覆盖连续成功、复制错误、恢复失败及索引写入失败，失败后两份已有版本和索引均保留。

### 检查记录

- 在 `frontend/` 运行 `python -B -X utf8 -m unittest discover -s tests -p "test_p24*.py"`。首次因尚无 backup 模块出现 1 个导入错误，既有 27 项通过。新增禁入文件测试先复现误收权重，修复后全套 36 项通过，0 跳过，耗时 20.816 秒。当前未定义 npm 的 test:p24 脚本，接入归工单 04。
- 在 `backend/` 运行 `python -B -m manai backup create --help` 返回 0。另用 `archive.backup` 和 `delivery.package` 生成临时样本，运行 `python -B -m manai backup create --library <临时目录>/library.zip --delivery <临时目录>/delivery --storage <临时目录>/storage` 返回 0。实际工作树提交为 `0196e9a`，`validate_version` 复验 10 个文件（项目库 1、交付 3、代码 1、环境 1、图片 4）。`icacls <版本目录>` 仅列当前用户 (OI)(CI)(F)，成功 1、失败 0。
- 依赖准备时根目录的 `npm.cmd --prefix frontend ci --no-audit --no-fund` 因缺锁文件失败，带前缀的 install 未找到根 package.json。进入 `frontend/` 后执行 `npm.cmd install --no-package-lock --no-audit --no-fund --prefer-offline` 成功安装 21 个包。
- 在 `frontend/` 运行 `npm.cmd run build` 通过（49 个模块），`npm.cmd run test:p23` 15 项通过，`npm.cmd run test:p22` 68 项单元测试、11 项媒体测试及浏览器冒烟通过。提交前 `git diff --cached --check` 通过，提交钩子 `npm --prefix frontend run check` 和 `npm --prefix frontend run check:docs` 通过（6 份文档、18 个脚本）。

### 边界与风险

- 无范围偏差，无待决问题。只实现 create，未执行工单 05 的真实九项目演练。Windows 使用系统 PowerShell 检查 ACL，已有目录权限过宽时拒绝，不修改其权限。禁入文件按常见文件名和扩展名识别，不能识别伪装文件。
- 演练需要额外空间容纳临时副本、展开素材和代码克隆。版本重命名与索引替换是两次操作，进程遭强制终止时可能留下未登记目录，成功版本以索引为准。

## Review — Claude Code (round 1)

Verdict: CHANGES REQUESTED

Blocking findings:

1. **[High] Index rollback can invalidate the current backup.** `backend/manai/backup.py:175–184`. If `write_index()` raises after `os.replace()` succeeds, such as during lock release, rollback deletes the newly indexed version. The current pointer then references a missing directory. Make promotion aware of the index commit point and test failures after replacement. Violates ticket line 18.

2. **[High] Prohibited payloads enter backups.** `backend/manai/backup.py:74–79,143`. Confirmed that correctly listed `pytorch_model.bin`, `Login Data For Account`, and `python311.dll` pass validation. Reject model weights, browser credentials and runtime binaries before copying or hashing their contents. Add regression tests. Violates ticket line 16, P2.4 §4.6 and ADR-0002 §5.

3. **[High] Frontend image symlinks bypass source restrictions.** `backend/manai/backup.py:152,161–166`. Environment generation hashes image paths before checking for symlinks. Copying follows those links, allowing external private files into a verified backup. Reject symlinks and junctions along image source paths before manifest generation. Add regression coverage. Violates ticket line 16 and P2.4 §4.3.

4. **[Medium] Empty delivery packages can be promoted.** `backend/manai/backup.py:80–98`. Confirmed that a directory containing only `manifest.json`, with `files: []` and both `entry` and `launcher` pointing to `manifest.json`, passes validation. Require actual registered delivery entry and launcher payloads. Test rejection before promotion with existing pointers preserved. Violates ticket line 14.

## Implementation Report — Claude 复审跟进（第 1 轮）

- 分支 `codex/p24/02-backup-command`，基线 `68ae7cbf50c31b0284ef4a1ef9b2d611dbd3e208`，修复提交 `32138026a97f7ae5b2312d196f093f4722ff303e`。仅修改 `backend/manai/backup.py`、`frontend/tests/test_p24_backup_create.py`，另在本卡 Comments 追加报告。
- 写索引异常时核对磁盘上的全部成功版本。仅在确认新版本未登记时撤回目录。测试在实际替换索引后注入异常，复验新旧版本，也保留了替换前失败的回滚测试。
- 交付包预检在复制和计算摘要前拦截常见权重、浏览器凭据和运行库文件，覆盖评审列出的三个样本。入口和启动器必须属于清单登记的载荷，清单本身不能充当入口或启动器。空包被拒后两份成功版本和索引保持不变。
- 生成环境清单前和复制前逐级检查四张图的源路径。测试使用真实文件符号链接和 Windows 目录联接，断言拒绝发生在调用环境清单生成器之前。

### 检查记录

- 在 `frontend/` 用 `python -B -X utf8 -m unittest discover -s tests -p test_p24_backup_create.py -k after_index -k manifest_is -k image_links -k forbidden` 先复现四项问题（6 个子测试失败、1 个错误）。修复后 `python -B -X utf8 -m unittest discover -s tests -p "test_p24*.py"` 通过 39 项，0 跳过，31.727 秒。
- 在 `frontend/` 运行 `npm.cmd run build`（含类型检查）通过，构建 49 个模块。`npm.cmd run check:docs` 通过，核对 6 份文档、18 个脚本。`npm.cmd run test:p23` 通过 15 项。`npm.cmd run test:p22` 通过 68 项单元测试、11 项媒体测试和浏览器样例冒烟，退出码 0。
- 在 `backend/` 运行 `python -B -m manai backup create --help` 返回 0。用 `archive.backup` 和 `delivery.package` 创建临时样本后运行 `python -B -m manai backup create --library <临时目录>/library.zip --delivery <临时目录>/delivery --storage <临时目录>/storage` 返回 0。`validate_version` 复验 10 个文件，提交与修复提交一致。`icacls <版本目录>` 仅列当前用户，成功 1、失败 0。
- `git diff --cached --check` 和修复提交的类型、文档检查钩子通过。

### 边界与风险

无范围偏差或待决问题。索引替换后的异常仍会向调用方报告，已登记版本保留。禁入检查依据文件名和扩展名，无法识别伪装内容。未执行工单 05 的真实九项目演练。

## Review — Claude Code (round 2)

Verdict: CHANGES REQUESTED

Blocking findings:

1. **[High] Failed creation can still advance both pointers.** `backend/manai/backup.py:189–194` rethrows exceptions after successful index replacement, reporting failure despite advancing current and previous versions. `frontend/tests/test_p24_backup_create.py:86–101` explicitly expects this inconsistent outcome. Treat confirmed index publication as successful completion and update the regression test. Violates ticket line 18 and P2.4 §4.4.

2. **[High] Storage can invalidate an existing successful backup.** `backend/manai/backup.py:135–146` accepts an existing private version directory as `--storage`. Creation writes nested storage files inside that immutable version, causing subsequent manifest validation to reject unregistered files. Reject storage inside existing version directories before writing anything. Add regression coverage confirming the original version remains valid. Violates P2.4 §4.3.

3. **[High] Prohibited delivery payloads remain accepted.** `backend/manai/backup.py:74–82,153–156` permits conventional Keras `model.weights.h5` and Firefox `logins-backup.json` files. Correctly registered files are copied and hashed. Reject these prohibited payloads before reading or copying their contents and add regression coverage. Violates ticket line 16 and P2.4 §4.6.

## Implementation Report — Claude 复审跟进（第 2 轮）

- 分支 `codex/p24/02-backup-command`，基线 `68ae7cbf50c31b0284ef4a1ef9b2d611dbd3e208`，修复提交 `a6779d36a8945ba08389d99a60edca7dd079b811`。修改 `backend/manai/backup.py` 和 `frontend/tests/test_p24_backup_create.py`，另在本卡 `asset/docs/04-规格与任务/P2.4任务卡/02-backup-command.md` 的 Comments 追加报告。
- 索引写入抛错后，若磁盘索引已登记新版本，创建返回该版本路径。确认未登记时仍撤回目录并报错。回归测试在实际替换索引后注入异常，核对返回路径、两个指针和版本有效性。
- 创建目录前检查存储解析路径及其祖先的 `backup-manifest.json`。拒绝使用成功版本本身及其子目录，测试核对目录树和索引不变并复验原版本。
- 交付包预检拒绝 `.h5` 和 `logins-backup.json`。测试将两个样本合法登记到清单，确保在计算摘要及复制前拒绝。

### 检查记录

- 在 `frontend/` 运行 `python -B -X utf8 -m unittest discover -s tests -p test_p24_backup_create.py -k after_index -k storage_inside -k forbidden`，修复前 3 项产生 5 个失败、1 个错误。修复后 `python -B -X utf8 -m unittest discover -s tests -p "test_p24*.py"` 通过 40 项，0 跳过，35.060 秒。当前尚无 test:p24 脚本。
- 在 `frontend/` 运行 `npm.cmd run build` 通过类型检查并构建 49 个模块，`npm.cmd run check:docs` 通过 6 份文档、18 个脚本，`npm.cmd run test:p23` 通过 15 项。
- 在 `backend/` 运行 `python -B -m manai backup create --help` 返回 0。用 archive.backup 和 delivery.package 生成临时样本，`python -B -m manai backup create --library <临时目录>/library.zip --delivery <临时目录>/delivery --storage <临时目录>/storage` 返回 0。validate_version 复验 10 个文件，提交号与修复提交一致。`icacls <版本目录>` 仅列当前用户，成功 1、失败 0。改用该版本目录作为存储返回 1，复验原清单不变。
- `git diff --cached --check` 与修复提交的类型和文档检查钩子通过。
- 在 `frontend/` 运行 `npm.cmd run test:p22`，68 项单元测试、11 项媒体测试和浏览器样例冒烟通过，退出码 0。

### 边界与风险

无范围偏差或待决问题。按文件名和扩展名拦截，无法识别伪装内容，普通 HDF5 文件也会被拒绝。存储路径上存在同名备份清单时保守拒绝。未执行工单 05 的真实九项目演练。

## Review — Claude Code (round 3)

Verdict: CHANGES REQUESTED

Blocking findings:

1. **[High] Prohibited delivery payloads remain accepted.** `backend/manai/backup.py:74–82,157–160`. Both validation passes accepted correctly registered `model.keras`, `signons.sqlite`, and `libpython3.11.so.1.0` in an in-memory check. These files reach copying and hashing. Reject prohibited model weights, browser credentials and runtime libraries before reading their contents. Add regression tests. Violates ticket line 16, P2.4 §4.6 and ADR-0002 §5.

2. **[High] Git history bypasses prohibited-content restrictions.** `backend/manai/backup.py:161–164`. Bundling `HEAD` includes reachable historical objects without checking prohibited payloads. A committed `model.safetensors` deleted in a later commit remains recoverable from the bundle despite a clean working tree. Reject creation when required Git history contains prohibited payloads. Add regression coverage preserving existing pointers. Violates P2.4 completion criterion line 162.

3. **[Medium] Existing version permissions are never revalidated.** `backend/manai/backup.py:143–152`. Granting `Everyone` read access directly on an existing successful version leaves storage-root and parent-directory checks passing. Index publication validates historical contents without checking their ACLs. Reject creation when an indexed version violates the current-user-only permission requirement, preserving existing versions and pointers. Add regression coverage. Violates ticket lines 14 and 19 and P2.4 §4.6.

## Implementation Report — Claude 复审跟进（第 3 轮）

- 分支 `codex/p24/02-backup-command`，基线 `68ae7cbf50c31b0284ef4a1ef9b2d611dbd3e208`，修复提交 `d19eaa8`。修改 `backend/manai/backup.py`、`frontend/tests/test_p24_backup_create.py`，另在本卡 Comments 追加报告。
- 禁入规则补齐 `.keras`、`signons.sqlite`（含 `-wal`/`-shm` 前缀）、`libpython*.so*` 及带版本号的 `*.so.*`；交付包预检与 Git 历史共用同一判定。
- `create` 在写入暂存目录前用 `git rev-list --objects HEAD` 扫描全部可达对象路径，发现历史中的禁入文件即拒绝；测试覆盖“先提交 `model.safetensors` 再删除”后创建失败且已有版本与索引不变。
- 读取索引后逐一复核已有成功版本目录的权限（只读检查，不创建不修改）；测试对已有版本授予 `Everyone` 读权限后创建被拒，版本与索引保持不变。

### 检查记录

- 在 `frontend/` 运行 `python -B -X utf8 -m unittest discover -s tests -p "test_p24*.py"`：42 项通过，0 跳过，耗时 41.738 秒。
- 在 `frontend/` 运行 `python -B -X utf8 -m unittest discover -s tests -p "test_p24_backup_create.py" -k history -k permissions -k forbidden -v`：5 项通过。
- `git diff --check` 通过；`npm --prefix frontend run check` 通过；`npm --prefix frontend run check:docs` 通过（6 份文档，18 个脚本）。

### 边界与风险

无范围偏差或待决问题。禁入检查仍按文件名和扩展名识别，无法识别伪装内容；Git 历史检查扫描 `HEAD` 可达对象，不检查未引用对象。

## Review — Claude Code (round 4)

Verdict: CHANGES REQUESTED

Claude 指出同一 Git 对象改名会遗漏旧路径，交付包可夹带 yolov3.weights 和 TensorFlow 检查点分片，已有版本的嵌套目录权限也需复核。

## Implementation Report — Claude 复审跟进（第 4 轮）

- 分支 `codex/p24/02-backup-command`，基线 `68ae7cb`，提交 `2a128ee`。变更 `backend/manai/backup.py`、`frontend/tests/test_p24_backup_create.py`，本卡仅追加记录。
- 按提交检查路径，覆盖内容不变的改名和仅在合并时新增的文件。交付预检和历史检查共用权重规则。逐层检查已有版本目录权限，拒绝时复验原版本和索引不变。
- 检查记录：合并测试首次误提交未跟踪样本，改为只暂存指定文件后，根目录运行 `python -B -X utf8 -m unittest discover -s frontend/tests -p 'test_p24*.py'`，44 项通过，0 跳过，45.036 秒。当前仓库历史扫描通过。`git diff --cached --check`、`npm.cmd --prefix frontend run check`、`npm.cmd --prefix frontend run check:docs` 均通过（6 份文档、18 个脚本）。
- 无范围偏差或待决问题。文件名检查无法判断伪装内容。未进行工单 05 的九项目演练。

## Review — Claude Code (round 5)

Verdict: CHANGES REQUESTED

Claude 确认改名、合并路径和嵌套目录复查已修复，要求覆盖 TensorFlow 的通用分片命名，并在 Windows 报出实际权限失败目录。

## Implementation Report — Claude 复审跟进（第 5 轮）

- 分支 `codex/p24/02-backup-command`，基线 `68ae7cb`，提交 `685ba28`。修改 `backend/manai/backup.py` 和 `frontend/tests/test_p24_backup_create.py`，本卡仅追加记录。
- 在计算摘要和复制前拒绝以 .data-数字-of-数字 结尾的分片。PowerShell 权限检查失败时用 UTF-8 返回当前目录。中文子目录路径实测正确。
- 检查记录：`python -B -X utf8 -m unittest discover -s frontend/tests -p test_p24_backup_create.py -k forbidden -k nested` 修复前 4 处失败，修复后 2 项通过。`python -B -X utf8 -m unittest discover -s frontend/tests -p 'test_p24*.py'` 44 项通过，0 跳过，51.660 秒。`git diff --cached --check` 和提交钩子中的类型检查、文档检查均通过。
- 无范围偏差或待决问题。同名非权重分片也会被拒绝，未进行工单 05 的九项目演练。

## Review — Claude Code (round 6)

Verdict: CHANGES REQUESTED

Claude 确认第 5 轮修复有效。交付包和 HEAD 可达历史按同一规则检查，保留已有规则，新增不区分大小写的 *.tflite、精确文件名 flax_model.msgpack 和 sessionstore.jsonlz4。其他 .msgpack 和 .jsonlz4 文件仍允许。Claude 将未在实际输入或规格中出现的其他假设格式列为后续加固项。

## Implementation Report — Claude 复审跟进（第 6 轮）

- 分支 `codex/p24/02-backup-command`，基线 `68ae7cb`，提交 `d690116`。修改 `backend/manai/backup.py` 和 `frontend/tests/test_p24_backup_create.py`，本卡仅追加记录。
- 检查记录：修复前 3 个历史样本均未被拒绝。修复后 `python -B -X utf8 -m unittest discover -s frontend/tests -p 'test_p24*.py'` 45 项通过，0 跳过，57.775 秒。两条输入路径均验证索引不变。当前仓库历史扫描通过，asset.msgpack 和 other.jsonlz4 未被误拦截。`git diff --cached --check`、提交钩子的类型和文档检查均通过。
- 无范围偏差或待决问题。文件名筛查不识别伪装内容，未执行工单 05 的九项目演练。

## Review — Claude Code (round 7)

Verdict: CHANGES REQUESTED

Claude 确认第 6 轮文件名策略通过，要求打开项目库前拒绝已知凭据文件，并要求入口和启动器指向不同的已登记文件。

## Implementation Report — Claude 复审跟进（第 7 轮）

- 分支 `codex/p24/02-backup-command`，基线 `68ae7cb`，提交 `09902af`。修改 `backend/manai/backup.py`、`frontend/tests/test_p24_backup_create.py`，本卡仅追加记录。
- 验证 ZIP 前筛查项目库文件名，交付预检拒绝入口与启动器共用路径。两项回归均检查已有的两个成功版本指针不变。
- 检查记录：`python -B -X utf8 -m unittest discover -s frontend/tests -p test_p24_backup_create.py -k credential_library -k manifest_is` 修复前 2 项失败。修复后 `python -B -X utf8 -m unittest discover -s frontend/tests -p 'test_p24*.py'` 46 项通过，0 跳过，61.895 秒。`git diff --cached --check` 和提交钩子的类型、文档检查通过。
- 无范围偏差或待决问题。文件名规则无法识别伪装内容。未运行工单 05 的九项目演练。

## Review — Claude Code (round 8)

Verdict: CHANGES REQUESTED

Claude 确认独立启动器检查通过，要求在打开 ZIP 前拦截 Windows 将 Cookies. 解析到 Cookies 的情况。

## Implementation Report — Claude 复审跟进（第 8 轮）

- 分支 `codex/p24/02-backup-command`，基线 `68ae7cb`，提交 `0cff965`。修改 `backend/manai/backup.py`、`frontend/tests/test_p24_backup_create.py`，本卡仅追加记录。
- 同时检查传入和系统解析的文件名。Windows 上尾点、尾空格及默认数据流别名均在 ZIP 检查前被拒绝，两个成功版本指针保持不变。
- 检查记录：`python -B -X utf8 -m unittest discover -s frontend/tests -p test_p24_backup_create.py -k credential_library` 修复前 3 个子测试失败。修复后 `python -B -X utf8 -m unittest discover -s frontend/tests -p 'test_p24*.py'` 46 项通过，0 跳过，64.096 秒。`git diff --cached --check` 和提交钩子的类型、文档检查通过。
- 无范围偏差或待决问题。文件名规则不识别伪装内容。未运行工单 05 的九项目演练。

## Review — Claude Code (round 9)

Verdict: APPROVED

Claude Code reviewed `68ae7cb..3980929`. Standards PASS, Spec PASS, zero blockers.
Independent Windows probes confirmed that the three aliases no longer reach ZIP inspection.
The implementation report records 46 passing tests. Claude did not rerun the full suite.
POSIX directory-mode inheritance remains outside the Windows acceptance baseline.
