import time
import uuid
import re
from app.core.errors import ServiceError
from app.core.logging import timed,event
from app.models.schemas import Decision, Target
from app.services.text import normalize,split_targets,relation_queries,evidence_span
from app.services.lab_result import result_queries, result_conflicts
from app.services.mapping import resolve_mapping,resolve_candidate_mapping
from app.services.rules import review_reasons

class CodingService:
    def __init__(self,settings,metadata,retrieval,llm):
        self.settings,self.meta,self.retrieval,self.llm=settings,metadata,retrieval,llm

    def run(self,request,request_id=None,search_only=False,targets_override=None,unified=False):
        started=time.perf_counter()
        timings,warnings={},[]
        version=request.source_version or self.settings.data['source_version']
        use_llm=request.enable_llm and not search_only
        whole_exact_id = None
        with timed('text_processing',timings):
            text=normalize(request.text)
            if not text: raise ServiceError('empty_text','输入不可为空白',422)
            # Local deterministic segmentation only. No model is invoked before retrieval.
            indexes=getattr(self.retrieval,'cache',{})
            kinds=('disease','procedure') if request.coding_type=='auto' else (request.coding_type,)
            dictionaries=[indexes[(k,version)].names for k in kinds if (k,version) in indexes]
            is_known=lambda name:any(normalize(name) in d for d in dictionaries)
            targets=split_targets(text,request.coding_type,is_known=is_known) if targets_override is None else targets_override
            if unified:
                whole = re.sub(r'[。!?]+$', '', text).rstrip()
                whole_hits = [row for kind in kinds
                              for row in self.retrieval.exact_target(whole, kind, version)] if whole else []
                if whole_hits:
                    matched_kinds = dict.fromkeys(row['coding_type'] for row in whole_hits)
                    targets = [Target(text=whole, coding_type=kind) for kind in matched_kinds]
                if len(whole_hits) == 1:
                    row = whole_hits[0]
                    if len(self.meta.exact(row['coding_type'], row['clinical_code'], version)) == 1:
                        whole_exact_id = row['id']
                unique = {(normalize(t.text), t.coding_type): t for t in targets}
                targets = list(unique.values())
            if not targets or not any(re.search(r'[A-Za-z0-9\u4e00-\u9fff]',t.text) for t in targets):
                raise ServiceError('no_valid_target','输入没有有效医学目标',422)
        maximum=self.settings.api['max_targets']
        if len(targets)>maximum: raise ServiceError('too_many_targets','独立编码目标超过数量限制',422)
        groups={}
        exact_work=[]
        retrieval_piece_count=0
        with timed('retrieval_total',timings):
            whole_recall = {}
            if unified and whole_exact_id is None:
                for kind in kinds:
                    rows, issues, _ = self.retrieval.search(text, kind, version, request.enable_rerank)
                    whole_recall[kind] = rows
                    warnings.extend({**issue, 'scope': 'whole_text', 'coding_type': kind} for issue in issues)
            for i,target in enumerate(targets):
                pieces=relation_queries(target.text,is_known) if targets_override is None else [target.text]
                equivalent=[]
                if target.smart:
                    pieces=result_queries(target.text,target.source_span)
                    equivalent_by_id={}
                    lookup=getattr(self.retrieval,'equivalent_result_names',None)
                    if lookup:
                        for piece in pieces:
                            for row in lookup(piece,target.coding_type,version):
                                equivalent_by_id.setdefault(row['id'],row)
                    equivalent=list(equivalent_by_id.values())
                # Only whole-target exact hits bypass retrieval, never substring matches.
                kinds_to_check=('disease','procedure') if targets_override is None and request.coding_type=='auto' else (target.coding_type,)
                exact_rows=[]
                for exact_kind in kinds_to_check:
                    if hasattr(self.retrieval,'exact_target'):
                        exact_rows.extend(self.retrieval.exact_target(target.text,exact_kind,version))
                    else:
                        exact_rows.extend(r for r in self.meta.all(exact_kind,version)
                                          if normalize(r['clinical_code']).lower()==normalize(target.text).lower()
                                          or normalize(r['clinical_name'])==normalize(target.text))
                # A model rewrite is only a query, not an automatic exact recommendation.
                # With recognized result variants, consider all equivalent records first.
                literal=not target.smart or (target.source_span and normalize(target.source_span)==normalize(target.text))
                if (not search_only and literal and (len(pieces)==1 or unified) and len(exact_rows)==1
                        and not any(row['id']!=exact_rows[0]['id'] for row in equivalent)):
                    exact_row=exact_rows[0]
                    variants=self.meta.exact(exact_row['coding_type'],exact_row['clinical_code'],version)
                    if len(variants)==1:
                        rid=f'{i}:{exact_row["coding_type"]}'
                        group={'reference_id':rid,'query_index':i,'query':target.scope_text or target.text,'retrieval_query':target.text,
                               'coding_type':exact_row['coding_type'],'candidates':[dict(exact_row, retrieval_origins=['exact'] + (['whole_text'] if any(r['id']==exact_row['id'] for r in whole_recall.get(exact_row['coding_type'],[])) else []))],'warnings':[], 'timings':{},
                               'match_method':'exact_code' if normalize(target.text).lower()==normalize(exact_row['clinical_code']).lower() else 'exact_name'}
                        groups[rid]=group
                        decision=Decision(code=exact_row['clinical_code'],candidate_id=exact_row['id'],status='recommended',
                                          reason='唯一标准名称或临床编码精确命中',evidence=[target.source_span or target.text],missing_information=[])
                        exact_work.append((group,target.text,decision))
                        continue
                # A mixed paragraph can contain diseases and procedures; do not discard either reference type.
                kinds=('disease','procedure') if targets_override is None and use_llm and request.coding_type=='auto' else (target.coding_type,)
                # These are retrieval windows, not confirmed diagnoses. Preserve the full
                # parent scope for LLM evidence, including qualifiers spanning a comma.
                retrieval_piece_count+=1 if target.smart else len(pieces)
                if retrieval_piece_count>maximum: raise ServiceError('too_many_targets','检索片段超过数量限制，请减少单次输入',422)
                for kind in kinds:
                    start=time.perf_counter()
                    # Auxiliary exact-equivalence index keeps both spellings visible even
                    # when BM25 drops +/- or a backend is unavailable.
                    batches=[];errors=[];stages={}
                    preferred={row['id']:row for row in equivalent}
                    for row in exact_rows:
                        if row['coding_type'] == kind:
                            preferred.setdefault(row['id'], row)
                    for piece in pieces:
                        if unified and piece == text:
                            batch,issues,clock=whole_recall[kind],[],{}
                        else:
                            batch,issues,clock=self.retrieval.search(piece,kind,version,request.enable_rerank)
                        batches.append(batch);errors.extend(issues)
                        for key,value in clock.items():stages[key]=stages.get(key,0)+value
                    if unified and text not in pieces:
                        batches.append(whole_recall[kind])
                    # Round-robin preserves candidates from every retrieval view.
                    candidates=[];seen_ids=set()
                    for rank in range(max((len(batch) for batch in batches),default=0)):
                        for batch in batches:
                            if rank<len(batch) and batch[rank]['id'] not in seen_ids:
                                seen_ids.add(batch[rank]['id']);candidates.append(dict(batch[rank]))
                    candidates.extend(row.copy() for key,row in preferred.items() if key not in seen_ids)
                    candidates.sort(key=lambda row: row['id'] not in preferred)
                    if unified:
                        for row in candidates:
                            cid=row['id']
                            row['retrieval_origins']=[origin for origin, present in (
                                ('exact', cid in preferred),
                                ('target', any(any(c['id']==cid for c in batch) for batch in batches[:len(pieces)])),
                                ('whole_text', any(c['id']==cid for c in whole_recall[kind]))
                            ) if present]
                    if target.smart:
                        basis=target.source_span or target.text
                        candidates=[c for c in candidates if not result_conflicts(basis,c['clinical_name'])]
                        priority={key:i for i,key in enumerate(preferred)}
                        candidates.sort(key=lambda c:priority.get(c['id'],len(priority)))
                    for rank,candidate in enumerate(candidates,1):candidate['final_rank']=rank
                    # Gate ordinary medical-text candidates before LLM coding.
                    if targets_override is None and not search_only:
                        threshold=self.settings.retrieval.get('medical_text_min_vector_score')
                        if threshold is not None:
                            before=len(candidates)
                            scored=[c for c in candidates if c.get('vector_score') is not None]
                            candidates=[c for c in candidates if c['id'] in preferred or c.get('vector_score') is None or c['vector_score'] >= threshold]
                            if scored and not any(c.get('vector_score', 0) >= threshold for c in scored):
                                issue={'code':'low_vector_similarity','message':f'最高向量相似度低于阈值 {threshold:.2f}，不进入 LLM 编码'}
                                errors.append(issue)
                                warnings.append(issue)

                            for rank,candidate in enumerate(candidates,1):candidate['final_rank']=rank
                    stages['retrieval_total_ms']=round((time.perf_counter()-start)*1000,3)
                    stages['retrieval_other_ms']=round(max(0,stages['retrieval_total_ms']-sum(stages.get(k,0) for k in ('hybrid_recall_ms','fusion_ms','reranker_ms'))),3)
                    rid=f'{i}:{kind}'
                    groups[rid]={'reference_id':rid,'query_index':i,'query':target.scope_text or target.text,
                                 'retrieval_query':target.text,'retrieval_queries':pieces,'coding_type':kind,
                                 'candidates':candidates,'warnings':errors,'timings':stages}
                    if target.smart:
                        groups[rid].update(smart=True, source_span=target.source_span,
                                           equivalent_ids={row['id'] for row in equivalent},
                                           equivalent_codes={row['clinical_code'] for row in equivalent})
        if unified:
            exact_ids = {decision.candidate_id for _, _, decision in exact_work}
            for group in groups.values():
                if group.get('match_method'):
                    continue
                group['candidates'] = [row for row in group['candidates']
                                       if row['id'] not in exact_ids or 'exact' in row.get('retrieval_origins', ())]
                for rank, row in enumerate(group['candidates'], 1):
                    row['final_rank'] = rank
        references=[{**g,'candidates':g['candidates'][:self.settings.retrieval['rerank_top_k']]}
                    for g in groups.values() if g['candidates'] and not g.get('match_method')]
        work=list(exact_work)
        llm_completed=False
        if use_llm and references:
            try:
                with timed('llm',timings): decisions=self.llm.decide_many(request.text,references)
                for decision in decisions:
                    if decision.reference_id not in groups: raise ServiceError('llm_reference_mismatch','模型参考组不合法')
                    group=groups[decision.reference_id]
                    chosen=next((c for c in group['candidates'][:self.settings.retrieval['rerank_top_k']]
                                 if c['id']==decision.candidate_id), None) if decision.candidate_id else None
                    if decision.candidate_id and chosen is None:
                        raise ServiceError('llm_outside_candidates','候选ID不属于对应参考组')
                    if decision.status=='no_match' and group['candidates']:
                        decision.status='need_review'
                        decision.reason=(decision.reason+'；模型未选中候选，保留检索结果供人工审核')[:160]
                    source_text = evidence_span(request.text, group['retrieval_query']) if unified else None
                    evidence = [source_text or decision.input_text] if source_text or decision.input_text else []
                    internal=Decision(code=chosen['clinical_code'] if chosen else None,
                                      candidate_id=decision.candidate_id, status=decision.status,
                                      reason=decision.reason, evidence=evidence,
                                      missing_information=decision.missing_information)
                    work.append((group,source_text or decision.input_text or group['retrieval_query'],internal))
                if len(work)>maximum: raise ServiceError('too_many_llm_targets','模型输出目标超过数量限制')
                llm_completed=True
            except ServiceError as exc:
                warnings.append({'code':exc.code,'message':exc.message})
                work=list(exact_work)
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
                warnings.append({'code':'llm_target_omitted','message':f'模型未覆盖第 {i+1} 个原文段落，返回待审核候选'})
            work.append((group,target.text,decision))
        if len(work)>maximum:
            raise ServiceError('too_many_results','结果数量超过配置上限，请减少单次输入',422)
        work.sort(key=lambda item:item[0]['query_index'])
        results=[]
        with timed('mapping_total',timings):
            for group,input_text,decision in work:
                start=time.perf_counter()
                stages={}
                selected=None
                candidates=group['candidates']
                pool=candidates[:self.settings.retrieval['rerank_top_k']]
                if len(group.get('equivalent_codes',()))>1 and (
                        decision.candidate_id is None or decision.candidate_id in group['equivalent_ids']):
                    decision=Decision(code=None,status='need_review',
                                      reason='检查结果写法等价，但对应多个编码，需人工核对',
                                      evidence=decision.evidence,missing_information=decision.missing_information)
                if decision.code:
                    chosen=next((c for c in pool if c['id']==decision.candidate_id and c['clinical_code']==decision.code), None)
                    if chosen is None:
                        raise ServiceError('llm_outside_candidates','选择的候选ID及编码不属于对应检索候选')
                    with timed('mapping',stages): selected=resolve_candidate_mapping(self.meta,decision.candidate_id,group['coding_type'],version)
                    threshold=self.settings.retrieval.get('minimum_reranker_score')
                    if threshold is not None and chosen.get('reranker_score') is not None and chosen['reranker_score']<threshold:
                        decision.status='need_review';decision.reason+='；重排序相关度低于配置阈值'
                    if selected['clinical'] is None or selected['conflict'] or selected.get('requires_review') or selected['insurance']['mapping_status']!='mapped': decision.status='need_review'
                    for review_reason in selected.get('review_reasons',[]):
                        decision.reason+='；'+review_reason
                    for reason in review_reasons(request.text if targets_override is not None else group['query'],selected):
                        decision.status='need_review';decision.reason+='；'+reason
                if (warnings or group['warnings']) and decision.status=='recommended': decision.status='need_review'
                result={'candidate_id':decision.candidate_id,'input_text':input_text,'coding_type':group['coding_type'],'source_version':version,
                        'retrieval_reference_id':group['reference_id'],
                        'match_method':group.get('match_method','retrieval'),
                        'retrieval_queries':group.get('retrieval_queries',[group['retrieval_query']]),
                        'clinical':selected['clinical'] if selected else None,
                        'insurance':selected['insurance'] if selected else {'code':None,'name':None,'mapping_status':'not_selected'},
                        'recommendation':{'rank':1,**{k:v for k,v in decision.model_dump().items() if k in Decision.model_fields}},
                        'sources':selected['sources'] if selected else [],
                        'variants':selected.get('variants',[]) if selected else [],'warnings':group['warnings']}
                if unified:
                    source_text = evidence_span(request.text, group['retrieval_query'])
                    result.update(source_text=source_text, search_term=group['retrieval_query'])
                    result['input_text'] = source_text or group['retrieval_query']
                if request.return_candidates:
                    with timed('candidate_mapping',stages): result['candidates']=[self.public_candidate(c,request.debug) for c in candidates[:request.top_k]]
                stages['target_total_ms']=round((time.perf_counter()-start)*1000,3)
                stages['target_other_ms']=round(max(0,stages['target_total_ms']-stages.get('mapping_ms',0)-stages.get('candidate_mapping_ms',0)),3)
                if request.debug: result['timings']=stages
                results.append(result)
        timings['targets_total_ms']=round(timings['retrieval_total_ms']+timings['mapping_total_ms'],3)
        duration=round((time.perf_counter()-started)*1000,3)
        timings['request_other_ms']=round(max(0,duration-sum(timings.get(k,0) for k in ('text_processing_ms','llm_ms','targets_total_ms'))),3)
        errors=warnings+[error for group in groups.values() for error in group['warnings']]
        event('coding_complete',targets=len(results),elapsed_ms=duration)
        response={'request_id':request_id or str(uuid.uuid4()),'status':'degraded' if errors else 'success',
                  'results':results,'data_version':version,'processing_time_ms':duration,'warnings':warnings}
        if request.debug:
            response['timings']=timings
            response['retrievals']=[{k:g[k] for k in ('reference_id','query','retrieval_query','coding_type','timings','warnings')} for g in groups.values()]
        return response

    def public_candidate(self,row,debug):
        keys=['id','coding_type','source_version','clinical_code','clinical_name','additional_code','raw_clinical_code','code_field','final_rank','exact_code','exact_name','retrieval_origins']
        if debug: keys+=['keyword_score','vector_score','rrf_score','rrf_rank','reranker_score','sources']
        candidate={k:row[k] for k in keys if k in row}
        candidate['candidate_id']=row['id']
        mapping=resolve_candidate_mapping(self.meta,row['id'],row['coding_type'],row['source_version'])
        candidate.update(insurance=mapping['insurance'],mapping_sources=mapping['sources'],clinical_conflict=mapping['conflict'],
                         mapping_variants=mapping.get('variants',[]),requires_review=mapping.get('requires_review',False))
        return candidate
