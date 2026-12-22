"""模型 HTTP 客户端公共基类与批处理/排序校验工具函数。"""

import math
import time
import httpx

from app.core.errors import ServiceError
from app.core.logging import event


class ModelHTTP:
    """封装带超时、重试与审计日志的 OpenAI 兼容 HTTP 模型调用客户端。"""

    def __init__(self, config, client=None):
        """初始化模型 HTTP 客户端。

        Args:
            config: 模型配置对象（含 base_url、model、api_key、timeout、max_retries、provider）。
            client: 可选的外部 httpx.Client 实例，便于测试注入或连接复用。
        """
        self.config = config
        self.client = client or httpx.Client(timeout=config.timeout, trust_env=False)
        self.audit = None

    def post(self, endpoint, payload, max_retries=None):
        """向模型服务发送 POST 请求并在可重试错误时执行指数退避重试。

        Args:
            endpoint: 接口路径后缀（如 '/embeddings'；为空则直接使用 base_url）。
            payload: JSON 请求体字典。
            max_retries: 可选的重试次数覆盖值，默认为 config.max_retries。

        Returns:
            解析后的 JSON 响应对象。

        Raises:
            ServiceError: 配置缺失、响应非法或重试耗尽时抛出。
        """
        c = self.config
        if not c.base_url or not c.model:
            raise ServiceError('model_not_configured', '模型地址或名称未配置')
        url = c.base_url.rstrip('/')
        if endpoint and not url.endswith(endpoint):
            url += endpoint
        headers = {'Authorization': f'Bearer {c.api_key}'} if c.api_key else {}
        retries = c.max_retries if max_retries is None else max_retries

        for attempt in range(retries + 1):
            call_id = self.audit.request(payload, attempt) if self.audit else None
            try:
                response = self.client.post(url, json=payload, headers=headers, timeout=c.timeout)
                if self.audit:
                    self.audit.response(call_id, response)
                response.raise_for_status()
                return response.json()
            except httpx.HTTPStatusError as exc:
                # 仅对 408/429 及 5xx 服务端错误重试
                retryable = exc.response.status_code in (408, 429) or exc.response.status_code >= 500
                code = 'model_http_' + str(exc.response.status_code)
            except httpx.TimeoutException:
                code, retryable = 'model_timeout', True
            except httpx.RequestError:
                code, retryable = 'model_connection_error', True
            except ValueError:
                code, retryable = 'invalid_model_json', False

            event('model_call', provider=c.provider, error_code=code, attempt=attempt)
            if self.audit:
                self.audit.error(call_id, code)
            if not retryable or attempt == retries:
                raise ServiceError(code, '模型服务调用失败，请检查模型服务状态与配置')
            time.sleep(min(0.25 * 2 ** attempt, 2))

    def close(self):
        """关闭底层 HTTP 客户端及审计日志句柄。"""
        self.client.close()
        if self.audit:
            self.audit.close()


def batched(items, batch_size):
    """按固定批次大小切分序列。

    Args:
        items: 待切分的列表或序列。
        batch_size: 单批最大元素数。

    Yields:
        每个批次的切片。
    """
    for start in range(0, len(items), batch_size):
        yield items[start:start + batch_size]


def ordered_batch_items(items, expected_len, error_code, error_message):
    """按 index 字段排序并校验批量模型响应的完整性与连续性。

    Args:
        items: 含 'index' 键的模型返回条目列表。
        expected_len: 期望的条目数量（应等于输入批次长度）。
        error_code: 校验失败时抛出的业务错误码。
        error_message: 校验失败时抛出的错误提示。

    Returns:
        按 index 从 0 到 expected_len-1 严格排序后的条目列表。
    """
    try:
        ordered = sorted(items, key=lambda x: x['index'])
        if [x['index'] for x in ordered] != list(range(expected_len)):
            raise ValueError('index sequence mismatch')
        return ordered
    except (KeyError, TypeError, ValueError):
        raise ServiceError(error_code, error_message)


def finite_score(value):
    """将模型得分转为浮点数并校验其为有限值（排除 NaN / Inf）。

    Args:
        value: 原始分数值。

    Returns:
        合法的有限 float 分数。
    """
    number = float(value)
    if not math.isfinite(number):
        raise ValueError('non-finite score')
    return number
