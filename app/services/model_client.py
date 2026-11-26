import math
import time
import httpx
from app.core.errors import ServiceError
from app.core.logging import event

class ModelHTTP:
    def __init__(self, config, client=None):
        self.config = config
        self.client = client or httpx.Client(timeout=config.timeout, trust_env=False)
        self.audit = None

    def post(self, endpoint, payload, max_retries=None):
        c = self.config
        if not c.base_url or not c.model:
            raise ServiceError('model_not_configured', '模型地址或名称未配置')
        url = c.base_url.rstrip('/')
        if not url.endswith(endpoint): url += endpoint
        headers = {'Authorization': f'Bearer {c.api_key}'} if c.api_key else {}
        retries=c.max_retries if max_retries is None else max_retries
        for attempt in range(retries + 1):
            call_id=self.audit.request(payload,attempt) if self.audit else None
            try:
                response = self.client.post(url, json=payload, headers=headers, timeout=c.timeout)
                if self.audit: self.audit.response(call_id,response)
                response.raise_for_status()
                return response.json()
            except httpx.HTTPStatusError as exc:
                retryable = exc.response.status_code in (408, 429) or exc.response.status_code >= 500
                code = 'model_http_' + str(exc.response.status_code)
            except httpx.TimeoutException:
                code, retryable = 'model_timeout', True
            except httpx.RequestError:
                code, retryable = 'model_connection_error', True
            except ValueError:
                code, retryable = 'invalid_model_json', False
            event('model_call', provider=c.provider, error_code=code, attempt=attempt)
            if self.audit: self.audit.error(call_id,code)
            if not retryable or attempt == retries:
                raise ServiceError(code, '模型服务调用失败，请检查模型服务状态与配置')
            time.sleep(min(0.25 * 2 ** attempt, 2))

    def close(self):
        self.client.close()
        if self.audit: self.audit.close()

def finite_score(value):
    number = float(value)
    if not math.isfinite(number): raise ValueError('non-finite score')
    return number
