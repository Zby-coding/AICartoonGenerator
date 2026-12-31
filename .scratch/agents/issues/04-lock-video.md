# 04 · 跨工作树串行执行视频推理

Status: ready-for-agent
Blocked by: 无
Module: agent
Files: ["backend/manai/batch_lock.py","verify/test_agent_video_lock.py"]
Checks: [["python","-B","-m","unittest","verify.test_agent_video_lock"]]

## Handoff

- [Agent 协作自动化 V1.0](../spec.md) Q20、Q21。参照[协作手册](../../../docs/agents/collaboration.md)、[术语表](../../../asset/docs/01-产品与术语/GLOSSARY.md)和 [ADR-0003](../../../asset/docs/04-规格与任务/ADR-0003-任务调度与发布权限.md)。
- 规格基线 `80d9fad0c8d488f07a7d2f61893825338c4006c1`，本地集成分支 `integration/agent-workflow`，实现分支 `codex/agent/04-lock-video`。开工时固定集成分支提交，并在报告记录该 SHA。
- 范围包含 backend/manai/batch_lock.py、verify/test_agent_video_lock.py 以及直接视频入口（按需）。Python 标准库，隔离仓库或临时目录，无 GPU、无实际发布。先复现未实现行为再逐项实现，运行卡头检查和 `git diff --check`。
- 实现报告追加在本卡，交 Claude 审查。主线交付按批次授权另行处理。

## 验收标准

- [ ] 同一台机器的各工作树和服务共用视频推理锁，覆盖 Wan 与 H3 的生产入口。其他验收目录锁保留各自作用域。
- [ ] 用两个进程和不同工作树验证等待、退出后释放和异常结束可接管。使用临时目录验证互斥，单独说明真实媒体证据范围。

## Comments

## Implementation Report

- 分支 `codex/agent/04-lock-video`，开工基线 `12766eabd1f2b694b8d73340a27c6dc28406496b`，实现提交 `d48bc7dc0da43dcbfec552ab8f1f7294b0f9bbef`。
- 集成分支 `integration/agent-workflow` 的 `55ffecad25182f97d3d43b2190190683600a2dcb` 已合入任务分支，合并提交 `5b6b0e5b334c81ced402af2fae5b3d01b874a589`。
- 变更文件包括 `backend/manai/batch_lock.py`、`backend/manai/pipeline.py`、`verify/test_agent_video_lock.py` 及本卡。
- 最小实现：复用 `exclusive` 的系统文件锁和等待逻辑。视频进程只读打开同一个持久文件，关闭句柄或进程终止时由系统释放锁。按交接的直接入口范围，在 `pipeline.generate` 补上 Wan 视频提交至等待结束这一段的互斥。
- 文档：见本卡[用法与复验](#用法与复验)，含入口、机器共享路径和检查命令。
- 音视频：本轮验证进程互斥，ComfyUI 边界使用本地替身，未启动真实模型、配音或导出。生成、配音、导出耗时及画质、声音、字幕、音画同步均无实测数据。
- 风险与边界：本机实测 macOS arm64、Python 3.12.15，Windows 和跨系统账号访问权限待实机验证。独立 ComfyUI 在客户端异常退出后可能仍有在途任务，接管前按 Q20 核对服务队列。

### 用法与复验

进入视频推理前使用 `with video_worker(base):`。保留 `base` 调用参数，macOS 共用 `/tmp/manai-video-worker.lock`，Windows 共用 `%PROGRAMDATA%\ManAI\video-worker.lock`。每个验收目录仍用 `exclusive(path)`，同一路径重复领取即报占用。

- `rg video_worker backend/manai` 核对工作台 `local_video`、单镜 Wan `embedded_probe`、H3 `h3_probe` 以及 `run`、`redo` 共用的 `pipeline` 视频阶段。
- 测试结果：在仓库根目录执行 `python3.12 -B -m unittest verify.test_agent_video_lock`。首次跨工作树测试出现 `Two video workers entered together`，退出码 1。补测独立 ComfyUI 时同样复现提前提交，退出码 1。修复后及整合后各 5 项通过、0 跳过，退出码 0。
- 两个真实子进程分别加载临时工作树内的后端包，各用独立工作目录及 `TMPDIR`、`TEMP`、`TMP`。覆盖正常退出、强制终止后接管、Wan 提交前等待、等待服务期间持锁和验收目录隔离。
- `git diff --check`、`git diff --cached --check`、`git diff --check integration/agent-workflow HEAD` 和 `git merge-base --is-ancestor integration/agent-workflow HEAD` 均退出 0。
