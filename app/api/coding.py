import time
from fastapi import APIRouter,Depends,Request
from app.core.security import user_access
from app.core.errors import ServiceError
from app.models.schemas import CodingRequest,BatchRequest,CodingType,MedicalExtractRequest,RecommendRequest
from app.services.mapping import resolve_mapping
from app.api.recommend_response import recommend_response

router=APIRouter(prefix='/icdcoding',dependencies=[Depends(user_access)])

def execute(s,body,rid,search_only=False,compact=False):
    started=time.perf_counter()
    with s.data_lock.read():
        wait_ms=(time.perf_counter()-started)*1000
        result=s.coding.run(body,rid,search_only=search_only)
        if compact:
            result = recommend_response(result, body, s.meta)
    if body.debug:
        result['timings']['data_lock_wait_ms']=round(wait_ms,3)
        result['timings']['request_total_ms']=round((time.perf_counter()-started)*1000,3)
    return result

@router.post('/recommend')
def recommend(body:RecommendRequest,request:Request):
    s=request.app.state.services
    return execute(s,body,request.state.request_id,compact=True)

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
def recommend_extracted(body:RecommendRequest,request:Request):
    return recommend(body,request)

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
