# BM25 与单次批量 LLM 优化

LLM 参数已进一步统一为 OpenAI 兼容写法：response_format 对象、extra_body 扩展参数及独立 request_logging。最新配置与启动校验见 [LLM请求与日志配置](LLM请求与日志配置.md)。

日期：2026-11-02。本次保留 FastAPI 路径、请求参数、SQLite 精确医保映射及 Milvus Lite/Server 能力。

## 当前流程

```text
服务启动：加载各类型/版本 → BM25 + 关键词倒排 + 名称索引 + 临床编码前缀树

请求原文
  → 本地规则/检索窗口处理（没有模型调用）
  → 各组检索参考：BM25 与向量并行 → RRF → 可选 Reranker
  → 原文 + 全部相关临床参考，一次 LLM 请求输出全部疾病/手术结果
  → 每条临床编码经 SQLite 精确医保映射 → 结果与候选医保映射
```

关闭 LLM 或使用 search 接口时没有模型选码调用；没有检索到候选时不调用 LLM。Embedding / Reranker 是各自的检索模型，不计为 LLM 请求。

## BM25 和精确匹配

- `app/services/retrieval.py` 的 RetrievalService 在初始化、API 接收请求前预建已有数据集的索引。
- 关键词倒排表保存 token → 文档 ID 集合。查询只取这些命中文档，以及精确编码/名称命中的记录；只调用 `BM25Plus.get_batch_scores(tokens, ids)`，没有 `get_scores` 全库评分。
- 临床编码预建前缀树，查询按输入长度扫描，保留旧实现的前后边界、大小写、前导零、字母后缀和组合码语义；不再为库内每个编码构造正则。
- 查询不加载全量临床库、不重新计算 BM25 数据指纹、不建索引；快照锁只用于短时间读取快照引用，评分在锁外完成。
- 成功导入后只为发生内容变化的数据集刷新索引。幂等导入复用已有索引，失败刷新会使对应版本失效，避免继续检索旧记录。默认仅支持单 API 写入进程。
- 向量版本指纹改为只查询稳定 ID；向量命中元数据按命中 ID 批量查询，避免再读取所有字段。

BM25 与向量检索复用有界线程池，同时提交两条路径并等待完成，再执行融合。每条路径独立收集计时和错误，传递 request_id；某一路径失败可返回另一条路径的候选并明确降级。

## 一次 LLM 的输入输出

主要代码：`app/services/coding.py` 的 run、`app/services/llm.py` 的 decide_many / structured_once。提示词：`app/prompts/coding_prompt.py` 的 SYSTEM。原先的检索前 extract 和 EXTRACT 提示词已移除。

本地规则产生检索参考，不在检索前调用模型做实体抽取。开启 LLM 时，逗号可生成额外检索窗口，参考组仍保留完整父段落，因此模型可以使用跨逗号的限定条件；auto 同时收集疾病和手术参考。窗口不是确诊目标，模型在检索后根据完整原文一次规范化全部目标。

输入大致如下，每组只允许临床字段：

```json
{
  "text": "原始多疾病/手术描述",
  "references": [{
    "reference_id": "0:disease",
    "query": "对应原文范围",
    "coding_type": "disease",
    "candidates": [{"clinical_code": "候选临床编码", "clinical_name": "临床名称", "additional_code": ""}]
  }]
}
```

模型一次返回 `results` 列表，每条包含 reference_id、input_text、coding_type、code、status、reason、evidence、missing_information。允许一个参考组对应多个独立目标。

程序验证参考组、类型、候选范围、原文目标及证据，拒绝候选外编码、医保码冒充临床码、伪造证据或重复结果。医保信息不发给 LLM，临床名称和最终医保映射由数据库读取；缺失/冲突仍进入人工复核。

每个 recommend 请求最多 **1 次实际 LLM HTTP 请求**，包括 JSON 无效、HTTP 错误、超时情形，都不追加请求。原 llm.max_retries 保留配置兼容但不作用于本流程；Embedding/Reranker 的重试保持原配置。模型漏掉已切分的原文段落时，补充待审核检索候选，不发第二次 LLM 请求。复杂段落的语义完整性仍需业务审核。

batch 接口保持逐条任务隔离，每个 item 分别最多一次 LLM 调用。多目标输出较长时，可调整配置中的 llm.max_tokens；若输出截断，程序报校验失败并降级，不接受不完整 JSON。

## 新计时口径

```text
processing_time_ms
  = text_processing_ms
  + retrieval_total_ms
  + llm_ms（若执行，整次请求只有这一项）
  + mapping_total_ms
  + request_other_ms

targets_total_ms = retrieval_total_ms + mapping_total_ms
```

`retrievals[]` 每个参考组保存一次检索计时。`hybrid_recall_ms` 是两条路径并行的墙钟耗时；`keyword_search_ms` 与 `vector_retrieval_ms` 是其重叠子分支，不能直接相加。`results[*].retrieval_reference_id` 关联参考组；每条结果自己的 timings 只计最终映射、候选映射和结果组装，避免同一参考拆成多个目标后重复计费。

前端同步展示全局“LLM 一次性批量选码”，不再显示检索前“LLM 多目标提取”。

## 实测对比

使用同一完整湖北库的独立副本和实际 Embedding/Reranker，以下不启用 LLM，均为同机单次样本而非 P95 或并发承诺：

| 场景 | 优化前 | 优化后 | 比值 |
|---|---:|---:|---:|
| 疾病首次请求 | 8407.745 ms | 1086.512 ms | 7.74 倍 |
| 疾病缓存命中 | 6055.798 ms | 161.898 ms | 37.41 倍 |
| 手术首次请求 | 2871.883 ms | 212.343 ms | 13.52 倍 |
| 手术缓存命中 | 2352.895 ms | 110.363 ms | 21.32 倍 |
| 疾病+手术缓存命中 | 8384.234 ms | 287.699 ms | 29.14 倍 |

本轮服务初始化约 2310.647 ms，BM25 构建成本已前移到启动，未包含在表中请求耗时里。首次 Milvus 连接/集合加载仍会增加首请求耗时。疾病热请求关键词检索约 5.314 ms、其中编码精确匹配约 0.008 ms；旧实现单项全库正则约 5370.259 ms。

另用配置的真实 LLM 对“2型糖尿病，腹腔镜胆囊切除术”验证：HTTP 请求计数 **1**，一次输出 **2** 个临床结果 E11.900、51.2300，并从原库取得医保映射。该次总耗时 18380.290 ms，其中检索 536.957 ms、单次 LLM 17826.777 ms、映射 16.164 ms。当前该示例瓶颈已变为 LLM 推理/网络等调用耗时；没有测量模型服务端内部排队和推理分项，也不据此宣称临床准确性。

原始报告：`logs/timing-benchmark.json`（历史基线）、`logs/timing-benchmark-optimized.json`、`logs/timing-benchmark-llm.json`。已通过实际 Gradio 耗时表回调；测试使用独立数据副本，不作为第二个进程打开原 Lite 文件。

复测命令：

```powershell
.\.venv\Scripts\python.exe -m tools.benchmark_timings --ui
.\.venv\Scripts\python.exe -m tools.benchmark_timings --llm --output logs/timing-benchmark-llm.json
```

修改代码后重启 API 和 Gradio。无需重建原有向量索引；Embedding 模型及编码向量文本未改变。Docker/远程 Milvus 和生产并发性能仍需对应环境验收。

最终验证：**72 passed, 1 skipped**。包含真实 Embedding/Reranker、Milvus Lite 读写/重启，启动索引复用与变化刷新、倒排命中文档批量评分、编码边界/组合码、两路径并行及 request_id 传递、一次批量多疾病/手术、未知候选/医保码/伪造证据拦截、超时及无效 JSON 不追加调用、遗漏段落回退等。跳过项为 Docker；语法检查和 pip check 通过。
