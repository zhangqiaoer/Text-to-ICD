import hmac
from fastapi import Request
from app.core.errors import ServiceError

def authorize(request: Request,admin=False):
    security=request.app.state.services.settings.security
    expected=security.get('admin_key' if admin else 'api_key','')
    if admin and not expected:
        raise ServiceError('admin_disabled','管理接口未启用，请配置 ADMIN_API_KEY',403)
    provided=request.headers.get('X-Admin-Key' if admin else 'X-API-Key','')
    if expected and not hmac.compare_digest(provided,expected):
        raise ServiceError('unauthorized','访问凭据无效',401)

def user_access(request:Request): authorize(request)
def admin_access(request:Request): authorize(request,True)
