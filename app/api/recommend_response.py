"""将内部编码结果投影为前端推荐接口精简响应契约。"""

from collections import Counter


def _insurance_options(insurance, variants):
    """合并主医保映射与多版本变体映射为去重后的候选项列表。"""
    options = {}
    code, name = insurance.get('code'), insurance.get('name')
    if code:
        options[code, name] = {'code': code, 'name': name}
    for row in variants:
        code, name = row.get('insurance_code'), row.get('insurance_name')
        if code:
            options[code, name] = {'code': code, 'name': name}
    return list(options.values())


def _candidate(row, include_sources, debug):
    """按开关裁剪单条候选记录的返回字段。"""
    keys = ('candidate_id', 'clinical_code', 'clinical_name', 'code_field', 'final_rank', 'insurance')
    if debug:
        keys += ('keyword_score', 'vector_score', 'rrf_rank', 'reranker_score')
    result = {key: row[key] for key in keys if key in row}
    if include_sources:
        result['mapping_sources'] = row.get('mapping_sources', [])
    return result


def _clinical_response(clinical):
    """格式化临床编码对象；当存在主码+附加码时拼接为 clinical_code+additional_code。"""
    if clinical is None:
        return None
    result = {key: clinical[key] for key in ('code', 'name', 'code_field', 'additional_code')}
    code, additional = result['code'], result['additional_code']
    if result['code_field'] == 'clinical_code' and code and additional and code != additional:
        separator = '' if code.endswith(('+', '＋')) or additional.startswith(('+', '＋')) else '+'
        result['code'] = f'{code}{separator}{additional}'
        result['code_field'] = 'clinical_code+additional_code'
    return result


def recommend_response(result, request, repository):
    """将 CodingService.run() 的完整输出投影为前端推荐接口结构。

    Args:
        result: 内部编码服务返回字典。
        request: RecommendRequest 请求对象（控制 candidates/retrieval/sources/debug 字段开关）。
        repository: 元数据仓储对象，用于查询附加码关联表现名称与医保选项。

    Returns:
        精简后的响应字典（原位更新 results 与 counts）。
    """
    rows = []
    for row in result['results']:
        clinical = row['clinical']
        insurance = row['insurance']
        decision = row['recommendation']
        texts = row.get('source_texts') or [row.get('source_text') or row['input_text']]
        item = {
            'candidate_id': row['candidate_id'],
            'coding_type': row['coding_type'],
            'source_texts': texts,
            'clinical': _clinical_response(clinical),
            'insurance': {**insurance, 'options': _insurance_options(insurance, row.get('variants', []))},
            'recommendation': {key: decision[key] for key in ('status', 'reason', 'evidence', 'missing_information')},
            'related_manifestations': [],
            'warnings': row['warnings'],
        }
        # 存在不同编码的附加码时，补充关联临床表现名称及医保映射选项
        if clinical and clinical['additional_code'] and clinical['additional_code'] != clinical['code']:
            code = clinical['additional_code']
            matches = repository.exact(row['coding_type'], code, row['source_version'])
            names = {match['clinical_name'] for match in matches}
            item['related_manifestations'].append({
                'clinical_code': code,
                'clinical_name': next(iter(names)) if len(names) == 1 else None,
                'insurance_options': _insurance_options({}, matches),
            })
        if request.return_candidates:
            item['candidates'] = [
                _candidate(candidate, request.include_sources, request.debug)
                for candidate in row.get('candidates', [])
                if candidate['candidate_id'] != row['candidate_id']
            ]
        if request.include_retrieval:
            item.update({
                key: row[key]
                for key in ('search_term', 'match_method', 'retrieval_queries', 'retrieval_reference_id')
                if key in row
            })
        if request.include_sources:
            item['sources'] = row['sources']
        if request.debug and 'timings' in row:
            item['timings'] = row['timings']
        rows.append(item)

    counts = Counter(row['coding_type'] for row in rows if row['clinical'])
    result['counts'] = {kind: counts[kind] for kind in ('disease', 'procedure')}
    result['results'] = rows
    return result
