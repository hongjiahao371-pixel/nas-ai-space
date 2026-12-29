# 检索与问答质量验收

生产质量不能只凭一次人工搜索判断。项目提供 `scripts/evaluate-quality.py`，用固定真实样本持续测量：

- 搜索首项和前五项命中率、Recall@K、MRR、首项置信度、负例误报数和 P50/P95 延迟
- 问答来源命中、最少来源数、答案关键事实覆盖率和 P50/P95 延迟
- 总通过率与可配置发布阈值

先复制样例并将占位文件名替换成当前媒体库中经过人工确认的真实文件名：

```bash
cp tests/quality-cases.example.json tests/quality-cases.local.json
export NAS_AI_API_TOKEN='从 NAS .env 读取，不要写入用例文件'
python3 scripts/evaluate-quality.py tests/quality-cases.local.json \
  --base-url http://NAS-IP:8766 \
  --output data/quality/latest.json
```

令牌只从环境变量读取，报告不会输出令牌。`quality-cases.local.json` 应保留在私有环境，不要把家庭文件名和问答样本发布到公共仓库。

### 如何填写检索用例

- `expected_exact` 填完整文件名。编号相近时建议使用这一项，避免把包含同一段文字的其他文件计为命中。`expected_any` 保留子串匹配。两者都忽略大小写。
- `forbidden_top1` 可填写不应排在首位的干扰项。预期完全没有结果时，单独设置 `expect_empty: true`。这类负例单独计算误报，不会提高正例的命中率和 MRR。
- 设置 `kind: "image"`、`semantic: true` 和 `media_first: true` 可测图片优先检索。首项和前五项命中率始终按相应位置统计，单条用例的通过条件与 MRR 仍看 `top_k`。
- 搜索用例缺少目标、同时声明正负目标、问答缺少 `expected_sources_any` 或整套用例为空时，验收失败。报告中没有对应样本的指标显示为 `null`。

### 检索结果如何解读

综合搜索用已索引的文字和画面描述核对视觉候选。完整型号、明确排除词和相近候选的文字证据会影响顺序。可从 `visual_reranked`、`rerank_reason` 和 `sources` 查看实际调整。没有图注的画面仍可正常命中。排除词用于降权，不能保证所有结果里都没有该物体。

「AI 搜画面」保留纯画面检索。「找相似」会在前五个有效候选中优先展示已有摘要确认的相同文件，或视觉分数相近且已有指纹相符的图片。该步骤不打开原片。原始 `multimodal_score` 保留，不能作为识别准确率。

建议至少维护 20 个搜索用例和 10 个问答用例，覆盖人物、物体组合、OCR、日期、视频台词、PDF 页码、Office 工作表、同义表达和无结果问题。每次更换视觉描述模板、Embedding 模型、精准重排提示词或融合排序权重后都运行同一套用例；只有指标达到阈值才部署。
