# 05 · 端到端验收

**What to build**　验证 P2.3 三项能力在真实数据与全新环境中成立，并完成全量回归。

**Blocked by**　01、02、03、04

**Status:** local-done（GitHub Actions 待推送后确认）

**定稿依据**　P2.3 §5、§7

## 验收标准

- [ ] GitHub Actions 在 `windows-latest` 跑通 `check`、`build`、`check:docs`、`test:p22`。本地等价步骤已通过；远端工作流尚未触发。
- [x] 真实交付包复制到仓库外临时目录，用全新浏览器配置打开对照页：31 条原片、5 份旧成片、评分页与候选原因可达，无越界引用。
- [x] 本地钩子安装后能拦住临时类型错误，恢复后通过。
- [x] 全量回归：`npm run test:p22`、`npm run build` 通过。
- [x] 记录真实交付包的路径、文件数、总字节数与校验结果。
