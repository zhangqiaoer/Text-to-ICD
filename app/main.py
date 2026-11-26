import time
import uuid
from contextlib import asynccontextmanager
from fastapi import FastAPI,Request
from fastapi.exceptions import RequestValidationError
from starlette.exceptions import HTTPException
from fastapi.responses import JSONResponse
from app.core.config import get_settings
from app.core.errors import ServiceError
from app.core.logging import configure,request_id,event
from app.services.container import Services
from app.api import coding,data,health

def create_app(settings=None,services=None):
    @asynccontextmanager
    async def lifespan(app):
        config=settings or get_settings()
        configure(config)
        app.state.services=services or Services(config)
        yield
        app.state.services.close()

    app=FastAPI(title='疾病与手术智能编码系统',version='1.0.0',lifespan=lifespan)

    @app.middleware('http')
    async def trace(request:Request,call_next):
        rid=str(uuid.uuid4())
        request.state.request_id=rid
        token=request_id.set(rid)
        start=time.perf_counter()
        try:
            response=await call_next(request)
            response.headers['X-Request-ID']=rid
            # Route template avoids logging literal patient data from URL paths.
            route=request.scope.get('route')
            event('api_access',method=request.method,route=getattr(route,'path','unmatched'),
                  status=response.status_code,elapsed_ms=round((time.perf_counter()-start)*1000,3))
            return response
        finally: request_id.reset(token)

    def error(request,code,message,status):
        return JSONResponse({'request_id':getattr(request.state,'request_id',None),
                             'error':{'code':code,'message':message}},status_code=status)

    @app.exception_handler(ServiceError)
    async def service_error(request,exc): return error(request,exc.code,exc.message,exc.status)

    @app.exception_handler(RequestValidationError)
    async def validation_error(request,exc):
        # Pydantic errors include original input values; never echo sensitive request bodies.
        return error(request,'validation_error','参数校验失败，请参阅 /docs 中的字段约束',422)

    @app.exception_handler(HTTPException)
    async def http_error(request,exc): return error(request,'http_'+str(exc.status_code),'请求资源不存在或方法不受支持',exc.status_code)

    @app.exception_handler(Exception)
    async def unexpected(request,exc):
        event('exception',error_type=type(exc).__name__)
        return error(request,'internal_error','服务执行失败，请使用 request_id 查阅日志',500)

    for router in (coding.router,data.router,health.router): app.include_router(router)
    return app

app=create_app()
