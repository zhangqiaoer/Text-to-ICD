"""服务存活检查与外部模型可用性探测 HTTP 路由（前缀 /api/v1）。"""

from fastapi import APIRouter, Depends, Request

from app.core.errors import ServiceError
from app.core.security import user_access

router = APIRouter(prefix='/api/v1')


@router.get('/health')
def health(request: Request):
    """存活检查：仅验证元数据 SQLite 可用，不依赖可选外部模型服务。"""
    s = request.app.state.services
    with s.meta.connection() as db:
        db.execute('SELECT 1')
    return {'status': 'ok', 'metadata': 'ready'}


@router.get('/models/status', dependencies=[Depends(user_access)])
def models(request: Request):
    """逐项探测 embedding、reranker 与 llm 模型服务状态。"""
    s = request.app.state.services
    results = {}
    probes = {
        'embedding': lambda: {'dimension': len(s.embedding.encode(['模型健康检查'])[0])},
        'reranker': lambda: {'count': len(s.reranker.rank('糖尿病', [{'searchable_text': '2型糖尿病'}]))},
        'llm': lambda: s.llm.probe(),
    }
    for name, probe in probes.items():
        try:
            results[name] = {'status': 'ready', 'details': probe()}
        except Exception as exc:
            results[name] = {
                'status': 'unavailable',
                'error_code': exc.code if isinstance(exc, ServiceError) else 'probe_failed',
            }
    return results
