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
