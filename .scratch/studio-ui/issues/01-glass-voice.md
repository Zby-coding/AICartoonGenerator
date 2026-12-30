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

## Implementation Report

- Branch: `codex/studio-ui/01-glass-voice`，基线 `3c1dbae641c8cebbfae2ccb312dd66553b426a71`，UI `848f54f2d78731b37fdf3165955f70feb90b686a`。
- Commit: `b7ef0a6577bac5119df76656fbbf8e716a42229c`，父提交为交接记录 `e95a218` 与原 UI 提交 `848f54f`。
- Changed files: `.scratch/studio-ui/spec.md`、本工单、`frontend/README.md`、`frontend/src/studio/{App.tsx,Home.tsx,Board.tsx,Studio.tsx,studio.css}`、`frontend/tests/p22_smoke.py`。
- Minimality: 保留 UI 分支的首页、创作侧栏及分镜布局，在侧栏布局中保留主线的实时配音弹窗和导出参数。复用现有表单样式和浏览器测试数据，区分快捷按钮与下拉框、侧栏与顶栏的无障碍名称。无后端、媒体算法、存储格式或依赖变更。
- Documentation: `frontend/README.md` 记录本机入口、逐镜覆盖、试听、静音和 MP4 导出，以及自动和实机验收步骤。
- Commands: `npm --prefix frontend run build`、`npm --prefix frontend run check`、`npm --prefix frontend run check:docs` 通过，检查 7 份文档、19 个脚本。最终 `npm --prefix frontend run test:p22` 通过 68 项单元/集成、11 项媒体检查及浏览器冒烟，包括新增的音色选择与刷新恢复。方形和竖屏样片均 240 帧，字幕边界误差 0 帧，视频推理使用测试素材。
- Checks: 仓库根目录运行 `python -B -X utf8 -m unittest discover -s verify -p "test_voice.py"` 18 项、同命令改用 `test_studio_assets.py` 1 项、`node --experimental-strip-types --test verify/motion.test.mjs` 7 项通过。在 frontend 运行 `python -B -X utf8 -u tests/video_ui.py` 通过混合素材、版本、导出、取消和恢复。两项 `git merge-base --is-ancestor` 均返回 0，`git diff --check 3c1dbae HEAD`、`git ls-files -u`、`git status --short` 输出均为空。
- Media: 同一 RTX 4060 Laptop、同一 Qwen3-TTS 0.6B、两张仓库插图，各 4 秒，Serena「天亮了。」与 Vivian「我们出发。」。Chrome 独立项目库、独立服务目录下逐镜点击试听，基线到合入版本用时分别为 66.484 → 23.281 秒（含首次加载）、8.469 → 10.266 秒。静音导出 1.688 → 1.485 秒，试听后复用音频导出 1.469 → 1.375 秒。单次计时受缓存与生成时长影响，不能推断性能变化。使用已有分镜图，无新图像或视频推理。
- Results: 两种导出的请求体各自与基线相同，H.264 1280×720、24 fps、8 秒，逐帧比对各 192 帧完全一致，核对两镜字幕。静音无音轨，有声 AAC 48 kHz；按 24 kHz 重采样后与各自试听 WAV 互相关，两段相对 0 秒、4 秒的偏移均为 0 ms，相关系数均大于 0.999。Chrome 1440×960 和 375×812 的预览及配音面板均无横向溢出，试听、逐镜保存、重载、关闭配音通过，无页面异常。
- Risks: 初跑发现同名选择器并已修正。重建时一次双风格测试刷新超时，定向及固定构建完整复跑通过。音色克隆仅验证入口及已有自动测试，未对真人音色进行主观评价。无待决事项，未推送。

## Claude Review

审核 SHA `62713f9a5d6fe7414c87df042887ef1d5ad76388`

## Standards

**通过，0 项阻塞。**

- 已核对合并提交双亲差异，复用远端 UI 和主线配音实现，无无关重构、新依赖或后端修改。
- 回归测试、使用文档及实施报告已提交，符合协作规范。
- 工作树干净，无未解决冲突或残留冲突标记，`git diff --check` 通过。

## Spec

**通过，0 项阻塞。**

- `3c1dbae` 与 `848f54f` 均为审核提交祖先，双方历史完整。
- 已核对玻璃 UI、合并后的 CSS、桌面及移动端截图，配音入口完整，无明显遮挡或重复。
- 主线配音状态、逐镜覆盖、试听、保存恢复及 MP4 导出语义保留。
- 已核对实测计时、导出请求体及字幕抽帧。静音和有声请求分别与基线一致，抽帧一致。实施报告记录两段配音同步偏移均为 0 ms。
- 本轮采用已有测试及媒体证据，未重跑测试。真人音色克隆的主观质量未实测，不影响本次集成验收。

Verdict: APPROVED
