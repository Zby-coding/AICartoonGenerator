# ADR-0001 · 检查入口与 CI 平台

## 状态

已采纳（2026-12-29，P2.3）

## 背景

P2.2 复盘发现：仓库没有受版本管理的 CI 或启用的 Git 钩子；运行手册引用了当前分支不存在的命令；部分回归依赖本机素材与显卡。

## 决策

- 用 GitHub Actions（`windows-latest`）跑无 GPU 检查：`npm run check`、`npm run build`、`npm run check:docs`、`npm run test:p22`。
- 本地 `.githooks/pre-commit` 只跑 `npm run check` 与 `npm run check:docs`，通过 `git config core.hooksPath .githooks` 启用。
- 真实 GPU 生产与依赖本机批次的 `verify:p22`、`media:p22`、`timeline:p22` 不进 CI，独立触发。
- 文档命令由 `frontend/tools/check-docs.mjs` 自动核对，不靠人工记忆。

## 理由

- 仓库为公开仓库，Actions 免费；`windows-latest` 自带 Chrome，与项目本机 Windows 环境一致。
- 本地钩子只做秒级检查，避免拖慢提交；完整回归放 CI。
- 无 GPU、无本机素材的检查才能在新工作树和 CI 上稳定复现。

## 代价

- CI 首次运行需确认 runner 自带 Chrome 与 FFmpeg 可用；缺失时在 workflow 中显式安装。
- 本地钩子需要每位开发者手动执行一次 `git config core.hooksPath .githooks`。
