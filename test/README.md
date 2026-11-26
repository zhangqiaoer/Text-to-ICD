# 编码检索向量文本评测

在项目根目录运行：

```bash
.venv-linux/bin/python test/evaluate_embeddings.py
```

输入：`test/evaluation_set_20.csv`。每行的 `record_id`、类型、版本及预期临床编码必须与 SQLite 对应。简称、错字和长句为人工构造，标签需编码员审核。可使用 `--dataset 路径` 更换 CSV（字段格式保持一致）。

输出：`test/results/summary.csv`、`per_case.csv`、`run_metadata.json`。一次运行会覆盖这三个文件；若需保留不同批次，用 `--output-dir test/results_批次名`。`test/vector_cache/` 保存按文本、模型和数据指纹区分的本地向量缓存；更换任一项自动重建，`--refresh-cache` 强制重算。默认每次将前 20 个不同编码交给 Reranker，可用 `--rerank-pool` 调整（至少 10）。

对每个疾病/手术及版本的完整 SQLite 语料计算余弦相似度，以临床编码去重；分别计算当前模板和仅名称的向量。两组使用相同查询、相同模型和相同 Reranker 输入格式。`dense_rank` 是全库向量排名，`rerank_rank` 是前 N 个向量候选重排后的排名；空值表示没有进入重排候选。Top 5/10 是唯一人工标注编码的命中率。分组汇总包含样例类型、疾病和手术，样本很小不可视为临床准确率。医保字段仅来自评测数据的 SQLite 映射，不参与检索。

本脚本评估纯向量召回和其后的重排，**不包含项目线上 BM25、RRF、自动类型识别和 LLM**；结果不能直接当成线上混合检索性能。整个过程不写 Milvus、不变更生产索引。调用实际 Embedding 和 Reranker 服务，需要完整语料生成两套向量，首次耗时及本地缓存磁盘占用较大。结果记录模型名称但不包含密钥。
