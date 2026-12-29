# 02 · 对照页交付包

**What to build**　一条命令把对照页、评分、项目快照与引用的原片/成片打成可离线迁移的独立交付包。

**Blocked by**　无

**Status:** done

**定稿依据**　P2.3 §4.3

## 验收标准

- [x] `python -m manai delivery package --source ... --reviews ... --out ... [--zip]` 生成保持仓库相对布局的交付包与 `打开对照页.cmd`。
- [x] 收录对照页、`evidence.json`、`projects.json`、9 个项目快照与素材、31 条原片、5 份旧成片、`p22-reviews`、`p22-pm` 与候选任务记录；排除模型权重、浏览器凭据与无关资料。
- [x] 扫描全部相对引用：包内可解析；缺文件时失败并列出引用文件与路径，不产出半成品；源文件只读，打包前后摘要不变。
- [x] 包内 `manifest.json` 记录 `entry`、`files[{path,size,sha256}]`、`counts`、`missing`；`--zip` 产出同名 zip 并记录 SHA-256。
- [x] 回归：小样本打包、缺文件失败、摘要一致、zip 重新校验。
