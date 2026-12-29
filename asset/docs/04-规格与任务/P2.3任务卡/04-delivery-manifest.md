# 04 · 交付清单

**What to build**　生成一份能核对代码提交、前端四张图、模型权重与运行库版本的交付清单。

**Blocked by**　无

**Status:** done

**定稿依据**　P2.3 §4.5

## 验收标准

- [x] `python -m manai delivery manifest --out <dir>` 生成 `delivery-manifest.json` 与 `DELIVERY.md`。
- [x] 清单包含 commit（HEAD、分支、远端、工作树是否干净）、四张前端图（路径、大小、SHA-256）、`backend/models/weights.json` 权重清单与本机路径/存在性、运行库版本与非敏感路径配置。
- [x] 生成脚本与模板进 Git；含本机路径的具体清单只写入交付目录，不入 Git。
- [x] 回归：清单字段齐全，四张图摘要与实际一致，不写入凭据。
