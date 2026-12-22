"""临床编码与医保编码映射解析及审核规则判定。"""

from app.core.errors import ServiceError


def resolve_mapping(repository, kind, code, version):
    """按临床编码查询并汇总对应的医保映射状态。

    Args:
        repository: 元数据仓储对象（需提供 exact 方法）。
        kind: 编码类型（disease / procedure）。
        code: 临床编码。
        version: 数据版本号。

    Returns:
        包含 clinical、insurance、sources、conflict、requires_review 与 variants 的映射字典。
    """
    rows = repository.exact(kind, code, version)
    if not rows:
        return {
            'clinical': None,
            'insurance': {'code': None, 'name': None, 'mapping_status': 'missing_clinical'},
            'sources': [],
            'conflict': False,
        }

    conflict = len(rows) > 1
    mappings = {(r['insurance_code'], r['insurance_name']) for r in rows}
    mapping_conflict = len(mappings) > 1
    code_value, name = next(iter(mappings)) if not mapping_conflict else ('', '')
    status = 'conflict' if mapping_conflict else 'mapped' if code_value and name else 'missing'

    return {
        'clinical': {'code': code, 'name': rows[0]['clinical_name']} if not conflict else None,
        'insurance': {'code': code_value or None, 'name': name or None, 'mapping_status': status},
        'sources': [s for r in rows for s in r['sources']],
        'conflict': conflict,
        'requires_review': any(r.get('code_field') == 'additional_code' for r in rows),
        'variants': rows if conflict else [],
    }


def resolve_candidate_mapping(repository, candidate_id, kind, version):
    """优先按候选记录唯一 ID 精确解析映射，并输出人工审核原因。

    Args:
        repository: 元数据仓储对象（需提供 record_by_id 与 exact 方法）。
        candidate_id: 候选记录稳定 ID。
        kind: 编码类型（disease / procedure）。
        version: 数据版本号。

    Returns:
        附加了 candidate_id、完整 clinical 信息、requires_review 与 review_reasons 的映射字典。

    Raises:
        ServiceError: 候选记录不存在或类型、版本不匹配时抛出。
    """
    row = repository.record_by_id(candidate_id, kind, version)
    if row is None:
        raise ServiceError('candidate_record_missing', '所选候选记录不存在或类型、版本不符')

    result = resolve_mapping(repository, kind, row['clinical_code'], version)
    result['candidate_id'] = row['id']
    result['clinical'] = {
        'code': row['clinical_code'],
        'name': row['clinical_name'],
        'additional_code': row['additional_code'],
        'raw_clinical_code': row['raw_clinical_code'],
        'code_field': row['code_field'],
    }
    result['sources'] = row['sources']

    reasons = []
    if row.get('code_field') == 'additional_code':
        reasons.append('原始主编码为空，附加码不能自动确认为独立主编码')

    # 主编码存在且医保映射唯一明确时，免除组合/附加码额外人工审核提示
    has_mapped_primary = (
        row.get('code_field') == 'clinical_code'
        and bool((row.get('raw_clinical_code') or '').strip())
        and result['insurance']['mapping_status'] == 'mapped'
    )
    if not has_mapped_primary:
        if any(mark in row['clinical_code'] or mark in row.get('additional_code', '') for mark in ('+', '*')):
            reasons.append('组合或新建编码规则尚未自动校验，需人工审核')
        if row.get('additional_code') and row.get('code_field') != 'additional_code':
            reasons.append('存在附加码，附加编码规则尚未自动校验')

    result['requires_review'] = bool(reasons) or result.get('requires_review', False)
    result['review_reasons'] = reasons
    return result
