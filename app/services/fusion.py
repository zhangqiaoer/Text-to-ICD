"""多路召回结果融合算法（RRF - Reciprocal Rank Fusion）。"""


def rrf(paths, k=60):
    """使用倒数排名融合算法合并多路候选列表。

    Args:
        paths: 字典，键为召回路径名，值为按该路相关性排序的候选列表。
        k: RRF 平滑常数，默认 60。

    Returns:
        按「精确编码优先 → RRF 分数降序 → 临床编码升序」排列并附加 rrf_score/rrf_rank/sources 的候选列表。
    """
    merged = {}
    for path, candidates in paths.items():
        # 单路内按唯一记录身份去重，避免重复累加权重
        seen = set()
        for rank, row in enumerate(candidates, 1):
            identity = (row['coding_type'], row['source_version'], row['id'])
            if identity in seen:
                continue
            seen.add(identity)
            if identity not in merged:
                merged[identity] = {**row, 'rrf_score': 0.0, 'sources': []}
            item = merged[identity]
            item['rrf_score'] += 1 / (k + rank)
            item['sources'].append(path)
            for key in ('keyword_score', 'vector_score', 'exact_code', 'exact_name'):
                if key in row:
                    item[key] = row[key]

    result = sorted(
        merged.values(),
        key=lambda x: (not x.get('exact_code', False), -x['rrf_score'], x['clinical_code']),
    )
    return [{**row, 'rrf_rank': i} for i, row in enumerate(result, 1)]
