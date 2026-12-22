"""app/services/coding.py

核心业务定位：ICD 疾病与手术智能编码主流程编排器。
职责：串联文本规范化与分段、全文/逐片段精确匹配、混合召回与候选去重、
LLM 批量选码、跨片段连续原文证据校验、医保映射解析以及诊断合并去重。
"""

import time
import uuid
import re
from app.core.errors import ServiceError
from app.core.logging import timed,event
from app.models.schemas import Decision, Target
from app.services.text import normalize,split_targets,relation_queries,evidence_span,numeric_query_variants,evidence_key,clean_retrieval_text,candidate_ranges,incomplete_recall_queries
from app.services.lab_result import result_conflicts
from app.services.mapping import resolve_candidate_mapping
from app.services.rules import review_reasons

MAX_LLM_WHOLE_CANDIDATES = 40

def _unique_round_robin(batches):
    """按轮询（round-robin）排名顺序合并多路候选并按记录 ID 去重。

    Args:
        batches: 多个已按相关性排序的候选列表。

    Returns:
        保留首次出现记录 ID 的去重候选列表。
    """
    rows = {}
    for rank in range(max(map(len, batches), default=0)):
        for batch in batches:
            if rank < len(batch):
                row = batch[rank]
                rows.setdefault(row['id'], row)
    return list(rows.values())


def _allocate_candidates(groups, whole_recall, exact_ids, reference_limit):
    """为每个文本片段保留高排名局部候选，并构建仅存在于全文召回中的补选池。

    Args:
        groups: 按 reference_id 组织的参考组字典（原地更新其 candidates）。
        whole_recall: 按编码类型组织的全文召回候选字典。
        exact_ids: 已走精确命中直通的记录 ID 集合。
        reference_limit: 单个片段保留的候选上限（在 auto 模式下由疾病和手术共享）。

    Returns:
        (总候选池数量, 去重轮询后的全文补选池列表) 二元组。
    """
    open_groups_by_target = {}
    for group in groups.values():
        if group.get('match_method'):
            continue
        rows = [row for row in group['candidates']
                if row['id'] not in exact_ids or 'exact' in row['retrieval_origins']]
        group['candidates'] = rows
        open_groups_by_target.setdefault(group['query_index'], []).append(group)

    for same_target in open_groups_by_target.values():
        # The limit belongs to the fragment, including both types in auto mode.
        ranked = _unique_round_robin([group['candidates'] for group in same_target])
        ranked.sort(key=lambda row: 'exact' not in row['retrieval_origins'])
        retained_ids = {row['id'] for row in ranked[:reference_limit]}
        for group in same_target:
            local = [row for row in group['candidates'] if row['id'] in retained_ids]
            group['candidates'] = [dict(row, final_rank=rank) for rank, row in enumerate(local, 1)]

    local_ids = {row['id'] for group in groups.values() for row in group['candidates']}
    whole_pool = _unique_round_robin([
        [dict(row, coding_type=kind, retrieval_origins=['whole_text'])
         for row in rows if row['id'] not in local_ids]
        for kind, rows in whole_recall.items()
    ])
    return len(local_ids) + len(whole_pool), whole_pool


def _whole_candidates_for_group(group, whole_pool):
    """为单个参考组筛选同编码类型且与检验结果不冲突的全文补选候选。

    Args:
        group: 单个参考组字典。
        whole_pool: 全文补选池列表。

    Returns:
        适用于该参考组的全文补选候选列表。
    """
    basis = group.get('source_span') or group['retrieval_query']
    check_results = group.get('check_lab_results')
    return [row for row in whole_pool if row['coding_type'] == group['coding_type']
            and (not check_results or not result_conflicts(basis, row['clinical_name']))]


class CodingService:
    """ICD 编码推荐与检索主服务，负责编排端到端编码流程并保证降级安全。"""

    def __init__(self,settings,metadata,retrieval,llm):
        """初始化编码服务。

        Args:
            settings: 应用全局配置对象。
            metadata: SQLite 元数据仓储。
            retrieval: 混合检索服务。
            llm: LLM 选码服务。
        """
        self.settings,self.meta,self.retrieval,self.llm=settings,metadata,retrieval,llm

    def run(self,request,request_id=None,search_only=False):
        """执行单次病历文本的疾病/手术编码推荐或纯候选检索流程。

        Args:
            request: CodingRequest 或 RecommendRequest 请求对象。
            request_id: 请求跟踪 ID；缺省时自动生成 UUID。
            search_only: 为 True 时仅执行检索与映射，不调用 LLM 选码。

        Returns:
            包含 request_id、status（success/degraded）、results、data_version、
            processing_time_ms、warnings（及 debug 模式下的耗时与检索诊断字段）的字典。
        """
        started=time.perf_counter()
        timings,warnings={},[]
        version=request.source_version or self.settings.data['source_version']
        recommend = not search_only
        use_llm = request.enable_llm and recommend
        whole_exact_id = None
        exact_debug = {}

        def lookup_exact(query, kind):
            variants = numeric_query_variants(query)
            if variants and request.debug:
                exact_debug[query, kind] = {
                    'query': query, 'coding_type': kind, 'variants': variants,
                }
            lookup = getattr(self.retrieval, 'exact_target', None)
            if lookup:
                return lookup(query, kind, version)
            key = normalize(query)
            return [r for r in self.meta.all(kind, version)
                    if normalize(r['clinical_code']).lower() == key.lower()
                    or normalize(r['clinical_name']) == key]

        # 阶段 1：文本规范化、规则分段与全文唯一精确命中判定
        with timed('text_processing',timings):
            text=normalize(request.text)
            if not text: raise ServiceError('empty_text','输入不可为空白',422)
            # Local deterministic segmentation only. No model is invoked before retrieval.
            kinds=('disease','procedure') if request.coding_type=='auto' else (request.coding_type,)
            targets=split_targets(text,request.coding_type,request.text)
            if recommend:
                strong_parts = candidate_ranges(text)
                # Keep the full-text query's section separators. Clean each strong
                # fragment after the boundaries have been determined.
                full_query = text
                cleaned_parts = [clean_retrieval_text(part) for part in strong_parts]
                if any(clean != part for clean, part in zip(cleaned_parts, strong_parts)):
                    full_query = '\n'.join(part for part in cleaned_parts if part)
                whole_source = strong_parts[0] if len(strong_parts) == 1 else text
                whole_query = cleaned_parts[0] if len(strong_parts) == 1 else full_query
                whole = re.sub(r'[。!?]+$', '', whole_query).rstrip()

                whole_hits = [row for kind in kinds
                              for row in lookup_exact(whole, kind)] if whole else []
                if len(whole_hits) == 1:
                    row = whole_hits[0]
                    if len(self.meta.exact(row['coding_type'], row['clinical_code'], version)) == 1:
                        whole_exact_id = row['id']
                        targets = [Target(text=whole, coding_type=row['coding_type'],
                                          source_span=evidence_span(request.text, whole_source))]
                unique = {(normalize(t.text), t.coding_type, t.context_queries): t for t in targets}
                targets = list(unique.values())
            if not targets or not any(re.search(r'[A-Za-z0-9\u4e00-\u9fff]',t.text) for t in targets):
                raise ServiceError('no_valid_target','输入没有有效医学目标',422)
        maximum=self.settings.api['max_targets']
        if len(targets)>maximum: raise ServiceError('too_many_targets','独立编码目标超过数量限制',422)
        groups={}
        exact_work=[]
        retrieval_piece_count=0
        # 阶段 2：全文召回 + 逐片段精确查码、检验结果等价键与混合召回
        with timed('retrieval_total',timings):
            indexes = getattr(self.retrieval, 'cache', {})
            dictionaries = [indexes[k, version].names for k in kinds if (k, version) in indexes]

            def is_known_for_recall(value):
                return any(normalize(value) in names for names in dictionaries)

            threshold = (self.settings.retrieval.get('medical_text_min_vector_score')
                         if recommend else None)
            whole_recall = {}
            whole_eligible = {}
            if recommend and whole_exact_id is None:
                for kind in kinds:
                    rows, issues, _ = self.retrieval.search(full_query, kind, version, request.enable_rerank)
                    whole_recall[kind] = rows
                    whole_eligible[kind] = _unique_round_robin([[
                        row for row in rows if threshold is None or row.get('vector_score') is None
                        or row['vector_score'] >= threshold
                    ]])
                    warnings.extend({**issue, 'scope': 'whole_text', 'coding_type': kind} for issue in issues)
            for i,target in enumerate(targets):
                pieces=relation_queries(target.text, is_known_for_recall)
                if recommend:
                    pieces = list(dict.fromkeys([
                        *target.context_queries, *pieces, *incomplete_recall_queries(target.text)
                    ]))
                equivalent=[]
                check_lab_results = recommend and target.coding_type == 'disease'
                if check_lab_results:
                    equivalent_by_id={}
                    lookup=getattr(self.retrieval,'equivalent_result_names',None)
                    if lookup:
                        for piece in pieces:
                            for row in lookup(piece,target.coding_type,version):
                                equivalent_by_id.setdefault(row['id'],row)
                    equivalent=list(equivalent_by_id.values())
                # Only whole-target exact hits bypass retrieval, never substring matches.
                kinds_to_check=('disease','procedure') if request.coding_type=='auto' else (target.coding_type,)
                exact_queries = (*target.context_queries, target.text) if recommend else (target.text,)
                exact_rows = _unique_round_robin([
                    [row for kind in kinds_to_check for row in lookup_exact(query, kind)]
                    for query in exact_queries
                ])
                if (recommend and not target.context_queries and len(exact_rows)==1
                        and not any(row['id']!=exact_rows[0]['id'] for row in equivalent)):
                    exact_row=exact_rows[0]
                    variants=self.meta.exact(exact_row['coding_type'],exact_row['clinical_code'],version)
                    if len(variants)==1:
                        rid=f'{i}:{exact_row["coding_type"]}'
                        group={'reference_id':rid,'query_index':i,'source_span':target.source_span,'query':target.scope_text or target.text,'retrieval_query':target.text,
                               'coding_type':exact_row['coding_type'],'candidates':[dict(exact_row, retrieval_origins=['exact'] + (['whole_text'] if any(r['id']==exact_row['id'] for r in whole_recall.get(exact_row['coding_type'],[])) else []))],'warnings':[], 'timings':{},
                               'match_method':'exact_code' if normalize(target.text).lower()==normalize(exact_row['clinical_code']).lower() else 'exact_name'}
                        groups[rid]=group
                        decision=Decision(code=exact_row['clinical_code'],candidate_id=exact_row['id'],status='recommended',
                                          reason='唯一标准名称或临床编码精确命中',evidence=[target.source_span or target.text],missing_information=[])
                        exact_work.append((group,target.text,decision))
                        continue
                # A mixed paragraph can contain diseases and procedures; do not discard either reference type.
                kinds=('disease','procedure') if use_llm and request.coding_type=='auto' else (target.coding_type,)
                # These are retrieval windows, not confirmed diagnoses. Preserve the full
                # parent scope for LLM evidence, including qualifiers spanning a comma.
                retrieval_piece_count+=len(pieces)
                if retrieval_piece_count>maximum: raise ServiceError('too_many_targets','检索片段超过数量限制，请减少单次输入',422)
                for kind in kinds:
                    start=time.perf_counter()
                    # Auxiliary exact-equivalence index keeps both spellings visible even
                    # when BM25 drops +/- or a backend is unavailable.
                    batches=[];errors=[];stages={}
                    preferred={row['id']:row for row in equivalent if row['coding_type'] == kind}
                    for row in exact_rows:
                        if row['coding_type'] == kind:
                            preferred.setdefault(row['id'], row)
                    for piece in pieces:
                        if recommend and piece == full_query:
                            batch,issues,clock=whole_recall[kind],[],{}
                        else:
                            batch,issues,clock=self.retrieval.search(piece,kind,version,request.enable_rerank)
                        batches.append(batch);errors.extend(issues)
                        for key,value in clock.items():stages[key]=stages.get(key,0)+value
                    basis = target.source_span or target.text
                    vector_scores = []

                    def filter_recall(rows):
                        kept = []
                        for row in rows:
                            if check_lab_results and kind == 'disease' and result_conflicts(basis, row['clinical_name']):
                                continue
                            score = row.get('vector_score')
                            if threshold is not None and score is not None:
                                vector_scores.append(score)
                                if score < threshold and row['id'] not in preferred:
                                    continue
                            kept.append(row)
                        return kept

                    # Keep the target's own eligible candidates separate from the
                    # whole-text pool, even when both reused the same search call.
                    recall = (_unique_round_robin([filter_recall(batch) for batch in batches])
                              if recommend else filter_recall(_unique_round_robin(batches)))
                    seen_ids = {row['id'] for row in recall}
                    candidates = [dict(row) for row in recall]
                    candidates.extend(dict(row) for row in filter_recall(
                        row for key, row in preferred.items() if key not in seen_ids))
                    candidates.sort(key=lambda row: row['id'] not in preferred)
                    if recommend:
                        for row in candidates:
                            cid = row['id']
                            row['retrieval_origins'] = (['exact'] if cid in preferred else []) + (
                                ['target'] if cid in seen_ids else [])
                    if vector_scores and max(vector_scores) < threshold:
                        issue = {'code':'low_vector_similarity',
                                 'message':f'最高向量相似度低于阈值 {threshold:.2f}，低分候选已过滤'}
                        errors.append(issue)
                        warnings.append(issue)
                    for rank, candidate in enumerate(candidates, 1):
                        candidate['final_rank'] = rank
                    stages['retrieval_total_ms']=round((time.perf_counter()-start)*1000,3)
                    stages['retrieval_other_ms']=round(max(0,stages['retrieval_total_ms']-sum(stages.get(k,0) for k in ('hybrid_recall_ms','fusion_ms','reranker_ms'))),3)
                    rid=f'{i}:{kind}'
                    groups[rid]={'reference_id':rid,'query_index':i,'source_span':target.source_span,'query':target.scope_text or target.text,
                                 'retrieval_query':target.text,'retrieval_queries':pieces,'coding_type':kind,
                                 **({'focus_text':target.text} if recommend and target.context_queries else {}),
                                 'candidates':candidates,'warnings':errors,'timings':stages}
                    if check_lab_results and kind == 'disease':
                        groups[rid].update(check_lab_results=True,
                                           equivalent_ids={row['id'] for row in equivalent},
                                           equivalent_codes={row['clinical_code'] for row in equivalent})
        # 阶段 3：片段内轮询配额分配与全文补选池（上限 MAX_LLM_WHOLE_CANDIDATES）构建
        candidate_pool_count = None
        whole_pool = []
        reference_limit = self.settings.retrieval['rerank_top_k']
        if recommend:
            exact_ids = {decision.candidate_id for _, _, decision in exact_work}
            candidate_pool_count, whole_pool = _allocate_candidates(
                groups, whole_eligible, exact_ids, reference_limit)
        references = [{**g, 'candidates':g['candidates'][:reference_limit],
                       'whole_candidates': _whole_candidates_for_group(g, whole_pool),
                       'source_text':g.get('source_span') or evidence_span(request.text, g['retrieval_query'])}
                      for g in groups.values() if use_llm and not g.get('match_method')]
        llm_whole_pool = []
        if use_llm and references:
            eligible_ids = {row['id'] for ref in references for row in ref['whole_candidates']}
            llm_whole_pool = [row for row in whole_pool if row['id'] in eligible_ids][:MAX_LLM_WHOLE_CANDIDATES]
            whole_rank = {row['id']: rank for rank, row in enumerate(llm_whole_pool, 1)}
            for ref in references:
                ref['whole_candidates'] = [
                    dict(row, whole_pool_rank=whole_rank[row['id']])
                    for row in ref['whole_candidates'] if row['id'] in whole_rank
                ]
        offered = {r['reference_id']: {c['id']: c for c in [*r['candidates'], *r['whole_candidates']]} for r in references}
        work=list(exact_work)
        # 阶段 4：LLM 批量选码与跨片段连续原文证据校验（单条失败隔离）
        llm_completed=False
        if use_llm and references:
            try:
                with timed('llm',timings): decisions=self.llm.decide_many(request.text,references)
                source_spans = [target.source_span for target in targets if target.source_span]
                original_key = evidence_key(request.text)
                for decision in decisions:
                    try:
                        if decision.reference_id not in offered: raise ServiceError('llm_reference_mismatch','模型参考组不合法')
                        group=groups[decision.reference_id]
                        chosen=offered[decision.reference_id].get(decision.candidate_id)
                        if decision.candidate_id and chosen is None:
                            raise ServiceError('llm_outside_candidates','候选ID不属于对应参考组')
                        source_text = group.get('source_span') or evidence_span(request.text, group['retrieval_query'])
                        quote = evidence_key(decision.input_text).strip()
                        if not quote or quote not in original_key or not any(quote in evidence_key(span) for span in source_spans):
                            raise ServiceError('invalid_extraction_evidence','编码目标不是对应原文片段的连续内容')
                        evidence = [evidence_span(request.text, decision.input_text.strip()) or decision.input_text]
                        internal=Decision(code=chosen['clinical_code'] if chosen else None,
                                          candidate_id=decision.candidate_id, status=decision.status,
                                          reason=decision.reason, evidence=evidence,
                                          missing_information=decision.missing_information)
                        work.append((group,source_text or decision.input_text or group['retrieval_query'],internal))
                    except ServiceError as exc:
                        warnings.append({'code': exc.code, 'message': exc.message,
                                         'reference_id': decision.reference_id})
                if len(work)>maximum: raise ServiceError('too_many_llm_targets','模型输出目标超过数量限制')
                llm_completed=True
            except ServiceError as exc:
                warning = {'code': exc.code, 'message': exc.message}
                if exc.code in ('llm_reference_mismatch', 'llm_outside_candidates',
                                'invalid_extraction_evidence', 'duplicate_llm_target'):
                    warning['scope'] = 'llm_decision'
                warnings.append(warning)
                work=list(exact_work)
        # 阶段 5：过滤已被实质选码覆盖的 no_match / no_target 弃权项，并对未覆盖段落兜底
        if recommend:
            substantive = {g['query_index'] for g, _, d in work if d.status != 'no_target'}
            selected_evidence = {(g['query_index'], evidence_key(d.evidence[0]).strip())
                                 for g, _, d in work if d.candidate_id and d.evidence}
            abstentions = set()
            filtered = []
            for entry in work:
                group, _, decision = entry
                index = group['query_index']
                if decision.status == 'no_match' and decision.evidence and (
                    index, evidence_key(decision.evidence[0]).strip()
                ) in selected_evidence:
                    continue
                if decision.status == 'no_target':
                    if index in substantive or index in abstentions:
                        continue
                    abstentions.add(index)
                filtered.append(entry)
            work = filtered
        covered={group['query_index'] for group,_,_ in work}
        for i,target in enumerate(targets):
            if i in covered: continue
            group=next((g for g in groups.values() if g['query_index']==i and g['coding_type']==target.coding_type and g['candidates']),groups[f'{i}:{target.coding_type}'])
            candidates=group['candidates']
            decision=Decision(code=None,status='need_review' if candidates else 'no_match',
                              reason='仅返回检索候选，需确认临床事实' if candidates else '未找到可用编码候选',evidence=[],missing_information=[])
            if candidates and not request.enable_llm and not request.enable_rerank and not search_only:
                decision=Decision(code=candidates[0]['clinical_code'],candidate_id=candidates[0]['id'],status='need_review',
                                  reason='按混合检索排名选取首位候选，需人工核对',evidence=[],missing_information=[])
            elif candidates and candidates[0].get('exact_code') and not search_only:
                decision=Decision(code=candidates[0]['clinical_code'],candidate_id=candidates[0]['id'],status='need_review',reason='临床编码精确命中，仍需确认原文事实',evidence=[],missing_information=[])
            if llm_completed and references:
                warnings.append({'code':'llm_target_omitted','reference_id':group['reference_id'],
                                 'message':f'模型未覆盖第 {i+1} 个原文段落，返回待审核候选'})
            work.append((group,target.text,decision))
        if len(work)>maximum:
            raise ServiceError('too_many_results','结果数量超过配置上限，请减少单次输入',422)
        work.sort(key=lambda item:item[0]['query_index'])
        results=[]
        # 阶段 6：临床/医保映射解析、审核规则降级判定与单条结果组装
        with timed('mapping_total',timings):
            for group,input_text,decision in work:
                start=time.perf_counter()
                stages={}
                selected=None
                candidates=group['candidates']
                pool = (offered.get(group['reference_id'], {}) if llm_completed else {})
                if decision.status not in ('no_target', 'no_match') and len(group.get('equivalent_codes',()))>1 and (
                        decision.candidate_id is None or decision.candidate_id in group['equivalent_ids']):
                    decision=Decision(code=None,status='need_review',
                                      reason='检查结果写法等价，但对应多个编码，需人工核对',
                                      evidence=decision.evidence,missing_information=decision.missing_information)
                if decision.code:
                    chosen = pool.get(decision.candidate_id) or next(
                        (c for c in candidates[:reference_limit] if c['id'] == decision.candidate_id), None)
                    if chosen is None or chosen['clinical_code'] != decision.code:
                        raise ServiceError('llm_outside_candidates','选择的候选ID及编码不属于对应检索候选')
                    with timed('mapping',stages): selected=resolve_candidate_mapping(self.meta,decision.candidate_id,group['coding_type'],version)
                    threshold=self.settings.retrieval.get('minimum_reranker_score')
                    if threshold is not None and chosen.get('reranker_score') is not None and chosen['reranker_score']<threshold:
                        decision.status='need_review';decision.reason+='；重排序相关度低于配置阈值'
                    if selected['clinical'] is None or selected['conflict'] or selected.get('requires_review') or selected['insurance']['mapping_status']!='mapped': decision.status='need_review'
                    for review_reason in selected.get('review_reasons',[]):
                        decision.reason+='；'+review_reason
                    for reason in review_reasons(group['query'],selected):
                        decision.status='need_review';decision.reason+='；'+reason
                if (any('reference_id' not in warning and warning.get('scope') != 'llm_decision' for warning in warnings) or group['warnings']) and decision.status=='recommended': decision.status='need_review'
                result={'candidate_id':decision.candidate_id,'input_text':input_text,'coding_type':group['coding_type'],'source_version':version,
                        'retrieval_reference_id':group['reference_id'],
                        'match_method':group.get('match_method','retrieval'),
                        'retrieval_queries':group.get('retrieval_queries',[group['retrieval_query']]),
                        'clinical':selected['clinical'] if selected else None,
                        'insurance':selected['insurance'] if selected else {'code':None,'name':None,'mapping_status':'not_selected'},
                        'recommendation':{'rank':1,**{k:v for k,v in decision.model_dump().items() if k in Decision.model_fields}},
                        'sources':selected['sources'] if selected else [],
                        'variants':selected.get('variants',[]) if selected else [],'warnings':group['warnings']}
                if recommend:
                    source_text = (group.get('source_span') or evidence_span(request.text, group['retrieval_query']))
                    result.update(source_text=source_text, search_term=group['retrieval_query'])
                    result['input_text'] = source_text or group['retrieval_query']
                if selected and chosen.get('retrieval_origins') == ['whole_text']:
                    result['selection_source'] = 'whole_text'
                if decision.status == 'no_target':
                    if request.debug:
                        result['debug_candidates'] = [self.public_candidate(c, True) for c in candidates[:request.top_k]]
                elif request.return_candidates:
                    with timed('candidate_mapping',stages): result['candidates']=[self.public_candidate(c,request.debug) for c in candidates[:request.top_k]]
                stages['target_total_ms']=round((time.perf_counter()-start)*1000,3)
                stages['target_other_ms']=round(max(0,stages['target_total_ms']-stages.get('mapping_ms',0)-stages.get('candidate_mapping_ms',0)),3)
                if request.debug: result['timings']=stages
                results.append(result)
        # 阶段 7：推荐模式下按疾病记录 ID 合并去重，并列保留所有关联原文片段与证据
        if recommend:
            merged = []
            diagnoses = {}
            for result in results:
                record_id = result['candidate_id']
                if not record_id or result['coding_type'] != 'disease':
                    merged.append(result)
                    continue
                snippets = [result.get('source_text'), *result['recommendation']['evidence']]
                snippets = list(dict.fromkeys(text for text in snippets if text))
                if record_id in diagnoses:
                    existing = diagnoses[record_id]
                    existing['source_texts'] = list(dict.fromkeys([*existing['source_texts'], *snippets]))
                    original = existing['recommendation']
                    additional = result['recommendation']
                    original['evidence'] = list(dict.fromkeys([*original['evidence'], *additional['evidence']]))
                    if original['status'] == 'recommended' and additional['status'] == 'need_review':
                        original.update(status=additional['status'], reason=additional['reason'],
                                        missing_information=additional['missing_information'])
                    continue
                result['source_texts'] = snippets
                diagnoses[record_id] = result
                merged.append(result)
            results = merged
        timings['targets_total_ms']=round(timings['retrieval_total_ms']+timings['mapping_total_ms'],3)
        duration=round((time.perf_counter()-started)*1000,3)
        timings['request_other_ms']=round(max(0,duration-sum(timings.get(k,0) for k in ('text_processing_ms','llm_ms','targets_total_ms'))),3)
        errors=warnings+[error for group in groups.values() for error in group['warnings']]
        event('coding_complete',targets=len(results),elapsed_ms=duration)
        response={'request_id':request_id or str(uuid.uuid4()),'status':'degraded' if errors else 'success',
                  'results':results,'data_version':version,'processing_time_ms':duration,'warnings':warnings}
        if request.debug:
            response['numeric_exact_queries']=list(exact_debug.values())
            if recommend:
                response['candidate_pool_count']=candidate_pool_count
                response['llm_whole_candidate_count'] = len(llm_whole_pool)
                response['whole_text_candidates'] = [
                    {key: row[key] for key in ('id', 'clinical_name', 'coding_type')} for row in whole_pool
                ]
            response['timings']=timings
            response['retrievals']=[{k:g[k] for k in ('reference_id','query','retrieval_query','coding_type','timings','warnings')} for g in groups.values()]
        return response

    def public_candidate(self,row,debug):
        """将内部候选记录转换为对外展示的候选字典，并附带医保映射及审核标记。

        Args:
            row: 内部候选记录字典。
            debug: 为 True 时附加 keyword/vector/rrf/reranker 分数与来源字段。

        Returns:
            对外候选字典。
        """
        keys=['id','coding_type','source_version','clinical_code','clinical_name','additional_code','raw_clinical_code','code_field','final_rank','exact_code','exact_name','retrieval_origins']
        if debug: keys+=['keyword_score','vector_score','rrf_score','rrf_rank','reranker_score','sources']
        candidate={k:row[k] for k in keys if k in row}
        candidate['candidate_id']=row['id']
        mapping=resolve_candidate_mapping(self.meta,row['id'],row['coding_type'],row['source_version'])
        candidate.update(insurance=mapping['insurance'],mapping_sources=mapping['sources'],clinical_conflict=mapping['conflict'],
                         mapping_variants=mapping.get('variants',[]),requires_review=mapping.get('requires_review',False))
        return candidate
