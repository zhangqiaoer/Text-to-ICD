def resolve_mapping(repository,kind,code,version):
    rows=repository.exact(kind,code,version)
    if not rows: return {'clinical':None,'insurance':{'code':None,'name':None,'mapping_status':'missing_clinical'},'sources':[],'conflict':False}
    conflict=len(rows)>1
    mappings={(r['insurance_code'],r['insurance_name']) for r in rows}
    mapping_conflict=len(mappings)>1
    code_value,name=next(iter(mappings)) if not mapping_conflict else ('','')
    status='conflict' if mapping_conflict else 'mapped' if code_value and name else 'missing'
    return {'clinical':{'code':code,'name':rows[0]['clinical_name']} if not conflict else None,
            'insurance':{'code':code_value or None,'name':name or None,'mapping_status':status},
            'sources':[s for r in rows for s in r['sources']], 'conflict':conflict,
            'requires_review':any(r.get('code_field')=='additional_code' for r in rows),
            'variants':rows if conflict else []}


def resolve_candidate_mapping(repository, candidate_id, kind, version):
    """Resolve the selected row first; expose code-level conflicts for review."""
    from app.core.errors import ServiceError
    row = repository.record_by_id(candidate_id, kind, version)
    if row is None:
        raise ServiceError('candidate_record_missing', '所选候选记录不存在或类型、版本不符')
    result = resolve_mapping(repository, kind, row['clinical_code'], version)
    result['candidate_id'] = row['id']
    result['clinical'] = {'code':row['clinical_code'], 'name':row['clinical_name'],
                          'additional_code':row['additional_code'],
                          'raw_clinical_code':row['raw_clinical_code'], 'code_field':row['code_field']}
    result['sources'] = row['sources']
    reasons=[]
    if row.get('code_field') == 'additional_code':
        reasons.append('原始主编码为空，附加码不能自动确认为独立主编码')
    has_mapped_primary = (
        row.get('code_field') == 'clinical_code'
        and bool((row.get('raw_clinical_code') or '').strip())
        and result['insurance']['mapping_status'] == 'mapped'
    )
    if not has_mapped_primary:
        if any(mark in row['clinical_code'] or mark in row.get('additional_code','') for mark in ('+', '*')):
            reasons.append('组合或新建编码规则尚未自动校验，需人工审核')
        if row.get('additional_code') and row.get('code_field') != 'additional_code':
            reasons.append('存在附加码，附加编码规则尚未自动校验')
    result['requires_review'] = bool(reasons) or result.get('requires_review',False)
    result['review_reasons'] = reasons
    return result
