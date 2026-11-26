import time
import re
from fastapi import APIRouter,Depends,Request
from app.core.security import user_access
from app.core.errors import ServiceError
from app.core.logging import event, timed
from app.models.schemas import CodingRequest,BatchRequest,CodingType,MedicalExtractRequest,Target
from app.services.text import evidence_key
from app.services.text import evidence_span
from app.services.mapping import resolve_mapping
from app.services.text import normalize

router=APIRouter(prefix='/api/v1/coding',dependencies=[Depends(user_access)])

def execute(s,body,rid,search_only=False):
    started=time.perf_counter()
    with s.data_lock.read():
        wait_ms=(time.perf_counter()-started)*1000
        result=s.coding.run(body,rid,search_only=search_only)
    if body.debug:
        result['timings']['data_lock_wait_ms']=round(wait_ms,3)
        result['timings']['request_total_ms']=round((time.perf_counter()-started)*1000,3)
    return result

@router.post('/recommend')
def recommend(body:CodingRequest,request:Request):
    s=request.app.state.services
    return execute(s,body,request.state.request_id)

def extraction_output(extracted):
    output = extracted.model_dump()
    if extracted.terms:
        output['terms'] = extracted.terms
    if extracted.unverified:
        output['unverified'] = extracted.unverified
    return output


@router.post('/extract')
def extract_medical_terms(body:MedicalExtractRequest,request:Request):
    """Extract source evidence and terms; no coding or rule-based segmentation."""
    s=request.app.state.services
    return extraction_output(s.medical_extractor.extract(body.text,s.settings.api['max_targets']))

@router.post('/recommend-extracted')
def recommend_extracted(body:CodingRequest,request:Request):
    """Extract first, then match each typed target without the rule splitter."""
    s=request.app.state.services
    started=time.perf_counter()
    extraction_timings={}
    with timed('medical_extraction', extraction_timings):
        extracted=s.medical_extractor.extract(body.text,s.settings.api['max_targets'])
    extraction_ms=extraction_timings['medical_extraction_ms']
    unverified=list(getattr(extracted,'unverified',[]) or [])
    unverified_warning={'code':'extraction_term_unverified','message':'以下术语未定位到原文依据，仍进入编码流程，请人工核对：'+'、'.join(unverified)} if unverified else None
    extraction_dump=extraction_output(extracted)
    event('medical_extraction_complete', disease_count=len(extracted.disease), operation_count=len(extracted.operation))
    items = []
    for field, kind in (('disease', 'disease'), ('operation', 'procedure')):
        entries = extracted.terms.get(field)
        if entries is None:
            entries = [{'search_term': term, 'source_text': evidence_span(body.text, term)}
                       for term in getattr(extracted, field)]
        items.extend(Target(text=entry['search_term'], scope_text=body.text, coding_type=kind,
                            smart=True, source_span=entry['source_text']) for entry in entries)
    evidence = evidence_key(body.text)
    items.sort(key=lambda target: evidence.find(evidence_key(target.source_span))
               if target.source_span else len(evidence))
    targets = [target for target in items if body.coding_type in ('auto', target.coding_type)]
    fallback=None
    lock_started=time.perf_counter()
    with s.data_lock.read():
        lock_wait_ms=round((time.perf_counter()-lock_started)*1000,3)
        # Only an empty extraction may fall back; do not reinterpret filtered-out types.
        # Look up the whole single sentence, without splitting or fuzzy retrieval.
        if not items:
            original=normalize(body.text)
            single=re.sub(r'[。！？!?]+$', '', original).strip()
            if single and not re.search(r'[\n;；。！？!?]',single):
                version=body.source_version or s.settings.data['source_version']
                kinds=('disease','procedure') if body.coding_type=='auto' else (body.coding_type,)
                matches=[row for kind in kinds for row in s.retrieval.exact_target(single,kind,version)]
                if len(matches)==1:
                    row=matches[0]
                    variants=s.meta.exact(row['coding_type'],row['clinical_code'],version)
                    if len(variants)==1:
                        targets=[Target(text=single,scope_text=body.text,coding_type=row['coding_type'])]
                        fallback={'method':'single_sentence_exact','query':single,'coding_type':row['coding_type']}
                        event('medical_extraction_exact_fallback', matched=True, coding_type=row['coding_type'])
        if not targets:
            reason='未抽取到可查询的疾病或手术术语' if not items else '抽取的术语与所选编码类型不一致'
            event('medical_extraction_no_targets', extraction_count=len(items), lock_wait_ms=lock_wait_ms)
            return {'request_id':request.state.request_id,'status':'needs_input','results':[],
                    'data_version':body.source_version or s.settings.data['source_version'],
                    'processing_time_ms':round((time.perf_counter()-started)*1000,3),
                    'warnings':([unverified_warning] if unverified_warning else [])+[{'code':'no_extracted_targets','message':reason}], 'extraction':extraction_dump, 'processing_mode':'llm_extract',
                    **({'timings':{'extraction_ms':extraction_ms,'data_lock_wait_ms':lock_wait_ms,'request_total_ms':round((time.perf_counter()-started)*1000,3)}} if body.debug else {})}
        result=s.coding.run(body,request.state.request_id,targets_override=targets)
    coding_ms=result['processing_time_ms']
    by_reference = {f'{i}:{target.coding_type}': target for i, target in enumerate(targets)}
    for item in result['results']:
        target = by_reference[item['retrieval_reference_id']]
        span = target.source_span if target.smart else evidence_span(body.text, target.text)
        item.update(search_term=target.text, source_text=span, source_located=span is not None)
        if span is not None and span != item['input_text']:
            item['original_text'] = span
    if unverified_warning: result['warnings'].insert(0,unverified_warning)
    result['extraction']=extraction_dump
    if fallback:
        result['extraction_fallback']=fallback
        result['warnings'].append({'code':'extraction_empty_exact_fallback','message':'AI 未抽取出术语，已使用单句原文精确命中编码库'})
    result['processing_mode']='llm_extract'
    result['processing_time_ms']=round((time.perf_counter()-started)*1000,3)
    if body.debug:
        timings=result.setdefault('timings',{})
        timings['extraction_ms']=extraction_ms
        timings['data_lock_wait_ms']=lock_wait_ms
        timings['request_other_ms']=round(timings.get('request_other_ms',0)+max(0,result['processing_time_ms']-extraction_ms-lock_wait_ms-coding_ms),3)
        timings['request_total_ms']=result['processing_time_ms']
    event('medical_coding_complete', target_count=len(targets), result_count=len(result['results']), elapsed_ms=result['processing_time_ms'], lock_wait_ms=lock_wait_ms, status=result['status'])
    return result

@router.post('/search')
def search(body:CodingRequest,request:Request):
    s=request.app.state.services
    return execute(s,body,request.state.request_id,search_only=True)

@router.post('/batch')
def batch(body:BatchRequest,request:Request):
    s=request.app.state.services
    if len(body.items)>s.settings.api['batch_limit']: raise ServiceError('batch_limit','批量请求超过配置上限',422)
    results=[]
    for i,item in enumerate(body.items):
        try:
            result=execute(s,item,f'{request.state.request_id}:{i}')
            results.append({'index':i,'result':result})
        except Exception as exc:
            results.append({'index':i,'error':{'code':exc.code if isinstance(exc,ServiceError) else 'internal_error',
                                               'message':exc.message if isinstance(exc,ServiceError) else '单条任务执行失败'}})
    return {'request_id':request.state.request_id,'items':results}

@router.get('/{kind}/{code}')
def exact(kind:CodingType,code:str,request:Request,source_version:str|None=None):
    s=request.app.state.services
    version=source_version or s.settings.data['source_version']
    with s.data_lock.read():
        rows=s.meta.exact(kind,code,version)
        if not rows: raise ServiceError('code_not_found','该类型和版本中不存在此编码',404)
        return {'coding_type':kind,'source_version':version,'records':rows,
                'mapping':resolve_mapping(s.meta,kind,code,version)}
