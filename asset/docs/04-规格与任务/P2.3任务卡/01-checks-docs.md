# 01 · 检查入口与文档命令

**What to build**　新工作树能按文档和 CI 跑通无 GPU 检查；本地 pre-commit 快速拦住类型错误与失效的文档命令。

**Blocked by**　无

**Status:** done

**定稿依据**　P2.3 §4.1、§4.2

## 验收标准

- [x] `.github/workflows/check.yml` 在 `push` master 与 `pull_request` 触发，使用 `windows-latest`，运行 `npm run check`、`npm run build`、`npm run check:docs`、`npm run test:p22`。
- [x] `.githooks/pre-commit` 只跑 `npm run check` 与 `npm run check:docs`，文档写明安装命令。
- [x] 运行手册中的 `verify`、`test:studio`、`test:local-ui`、`fixtures`、`npm start`、`backend/tests` 改为当前真实入口；历史审计文档只加当前替代命令注记。
- [x] `frontend/tools/check-docs.mjs`（`npm run check:docs`）扫描 README 与运行手册中的 `npm run <script>`，与 `frontend/package.json` 比对，报文件:行号。
- [x] 回归：临时文档写入不存在的 `npm run` 会失败并给文件:行号；当前文档通过。
