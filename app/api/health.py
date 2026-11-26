from fastapi import APIRouter,Depends,Request
from app.core.security import user_access
from app.core.errors import ServiceError

router=APIRouter(prefix='/api/v1')

@router.get('/health')
def health(request:Request):
    # Liveness is independent of optional models; dependency readiness is reported separately.
    s=request.app.state.services
    with s.meta.connection() as db: db.execute('SELECT 1')
    return {'status':'ok','metadata':'ready'}

@router.get('/models/status',dependencies=[Depends(user_access)])
def models(request:Request):
    s=request.app.state.services
    results={}
    probes={'embedding':lambda:{'dimension':len(s.embedding.encode(['模型健康检查'])[0])},
            'reranker':lambda:{'count':len(s.reranker.rank('糖尿病',[{'searchable_text':'2型糖尿病'}]))},
            'llm':lambda:s.llm.probe()}
    for name,probe in probes.items():
        try: results[name]={'status':'ready','details':probe()}
        except Exception as exc:
            results[name]={'status':'unavailable','error_code':exc.code if isinstance(exc,ServiceError) else 'probe_failed'}
    return results
