"""基于请求头密钥的接口访问鉴权依赖（支持普通用户与管理接口分级）。"""

import hmac

from fastapi import Request

from app.core.errors import ServiceError


def authorize(request: Request, admin=False):
    """校验请求头中的 API Key 或 Admin Key。

    Args:
        request: FastAPI Request 对象。
        admin: 为 True 时校验管理密钥（X-Admin-Key），未配置则默认禁用管理接口。

    Raises:
        ServiceError: 未启用管理接口（403）或凭据无效（401）时抛出。
    """
    security = request.app.state.services.settings.security
    expected = security.get('admin_key' if admin else 'api_key', '')
    if admin and not expected:
        raise ServiceError('admin_disabled', '管理接口未启用，请配置 ADMIN_API_KEY', 403)
    provided = request.headers.get('X-Admin-Key' if admin else 'X-API-Key', '')
    # 使用常量时间比较防止时序攻击
    if expected and not hmac.compare_digest(provided, expected):
        raise ServiceError('unauthorized', '访问凭据无效', 401)


def user_access(request: Request):
    """普通业务接口鉴权依赖。"""
    authorize(request)


def admin_access(request: Request):
    """管理接口（导入/重建/任务查询）鉴权依赖。"""
    authorize(request, True)
