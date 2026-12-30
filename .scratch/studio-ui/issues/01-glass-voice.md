# 01 集成浅色玻璃 UI 与现有配音功能

Status: ready-for-agent

## 手动交接

负责人 Codex，最终审核及本地主线合并由 Claude 负责。

- Spec: `.scratch/studio-ui/spec.md`
- 协作规则: `docs/agents/collaboration.md`
- Branch: `codex/studio-ui/01-glass-voice`
- Base: `3c1dbae641c8cebbfae2ccb312dd66553b426a71`
- UI: `848f54f2d78731b37fdf3165955f70feb90b686a`
- Source: `origin/100x/ui-light-glass`

## 实施

1. 从固定基线建立独立分支和工作树，用 apply_patch 落盘并提交规格与工单。
2. 核对 UI 固定 SHA，执行 git merge --no-ff <UI-SHA>。
3. 逐段解决 Studio.tsx、studio.css 及其他冲突，按规格保留新版视觉和现有配音、导出逻辑。
4. 检查自动合并区域的语义兼容性，完成合并提交及必要的最小修复。
5. 提交验证文档和实施报告，返回固定审核 SHA。

## 验收条件

- [ ] 浅色玻璃布局、样式及交互正常，配音控件无遗漏、遮挡或重复。
- [ ] 配音设置可修改、保存、恢复，参数正确传递，原有默认行为保持一致。
- [ ] 开启及关闭配音均可正常导出，原有导出参数和结果语义保持一致。
- [ ] 无未解决冲突、残留冲突标记或无关修改。
- [ ] 双方历史完整，工作树干净。

## 必要检查

- git status --short、git ls-files -u、git diff --check <Base> HEAD。
- 分别对 Base 和 UI 执行 git merge-base --is-ancestor <SHA> HEAD。
- 按仓库现有脚本运行前端类型检查、构建及相关测试，执行配音和导出回归测试。
- 浏览器实测 Studio 页面、配音设置及导出流程，保留截图或可复核证据。
- 同输入、参数、硬件对比基线与集成版本的实际配音及导出耗时，核验画面、声音、字幕和同步。记录适用的生成耗时。禁止以模拟结果替代实测。
- 检查受阻时记录具体原因、失败输出及未验证项。

## 文档与交付

提交使用及验证说明，操作入口变化时同步更新现有用户文档。

每轮在 Comments 下追加并提交 `## Implementation Report`，记录分支、实现 SHA、变更文件、命令及准确结果、偏差、风险和待决问题。以下三项各用独立一行填写实际证据。

- Minimality: 复用内容及必要修改。
- Documentation: 已提交文档路径及验证步骤。
- Media: 实测耗时、质量及同步结果。

仅在指定任务分支提交。禁止直接合入 master、推送或清理远程分支。Claude 按固定 SHA 审核 Standards 和 Spec，追加审核结论后负责本地合并。

## Open decisions

无待决产品问题。若发现无法同时保留双方既有行为的冲突，提交具体证据交 Claude 决策。

## Comments
