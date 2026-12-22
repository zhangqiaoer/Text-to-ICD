"""可选的 LLM 请求/响应审计日志记录器（与仅记录元数据的常规应用日志隔离）。"""

import logging
import re
import threading
import uuid
from logging.handlers import TimedRotatingFileHandler
from pathlib import Path

from app.core.config import ROOT
from app.core.logging import JSONFormatter, event


class SafeRotatingHandler(TimedRotatingFileHandler):
    """安全轮转日志处理器：写入失败时不向 stderr 打印可能含病历内容的原始日志。"""

    def handleError(self, record):
        """覆写默认错误处理，避免泄漏敏感病历文本。"""
        raise OSError('LLM payload log write failed')


class LLMRequestLogger:
    """带敏感字段脱敏与线程安全轮转写入的 LLM 载荷审计日志器。"""

    def __init__(self, config, secrets=()):
        """初始化 LLM 审计日志器。

        Args:
            config: 日志配置对象（含 enabled、save_input、save_output、path、retention_days）。
            secrets: 需要从日志中精确脱敏的密钥字符串集合。
        """
        self.config = config
        self.secrets = tuple(s for s in secrets if s)
        self.lock = threading.RLock()
        self.logger = None

    def redact_text(self, text):
        """对纯文本中的密钥、Bearer 令牌与敏感 JSON 字段值进行脱敏替换。"""
        for secret in self.secrets:
            text = text.replace(secret, '[REDACTED]')
        text = re.sub(r'(?i)Bearer\s+[^\s"\'\\<>]+', 'Bearer [REDACTED]', text)
        text = re.sub(
            r'(?i)("(?:authorization|api[_-]?key|access_token|password|secret|token)"\s*:\s*)"(?:\\.|[^"\\])*"',
            r'\1"[REDACTED]"',
            text,
        )
        return text

    def sanitize(self, value):
        """递归脱敏字典、列表与字符串中的敏感字段。"""
        if isinstance(value, dict):
            result = {}
            for key, item in value.items():
                normalized = str(key).lower().replace('-', '_')
                sensitive = (
                    normalized in ('authorization', 'apikey', 'api_key', 'access_token', 'password', 'secret', 'token')
                    or normalized.endswith(('_api_key', '_password', '_secret'))
                )
                result[key] = '[REDACTED]' if sensitive else self.sanitize(item)
            return result
        if isinstance(value, (list, tuple)):
            return [self.sanitize(v) for v in value]
        if isinstance(value, str):
            return self.redact_text(value)
        return value

    def write(self, stage, call_id, **fields):
        """线程安全地写入一条脱敏后的审计日志记录。"""
        try:
            with self.lock:
                if self.logger is None:
                    path = Path(self.config.path)
                    if not path.is_absolute():
                        path = ROOT / path
                    path.parent.mkdir(parents=True, exist_ok=True)
                    handler = SafeRotatingHandler(
                        path,
                        when='midnight',
                        backupCount=self.config.retention_days,
                        encoding='utf-8',
                        delay=True,
                    )
                    handler.setFormatter(JSONFormatter())
                    self.logger = logging.Logger('icd.llm_io.' + uuid.uuid4().hex, level=logging.INFO)
                    self.logger.propagate = False
                    self.logger.addHandler(handler)
                self.logger.info(self.sanitize({'stage': stage, 'call_id': call_id, **fields}))
        except Exception as exc:
            # 日志写入失败不能触发模型重试，也不能将病历内容泄漏到 stderr
            event('llm_io_log_failed', error_type=type(exc).__name__)

    def request(self, payload, attempt):
        """记录一次 LLM 请求并返回关联 call_id。"""
        call_id = str(uuid.uuid4())
        if self.config.enabled and self.config.save_input:
            self.write('llm_request', call_id, attempt=attempt, payload=payload)
        return call_id

    def response(self, call_id, response):
        """在状态码校验及 JSON 解析之前记录原始 HTTP 响应。"""
        if self.config.enabled and self.config.save_output:
            self.write('llm_response', call_id, http_status=response.status_code, raw_response=response.text)

    def error(self, call_id, code):
        """记录一次 LLM 调用错误事件。"""
        if self.config.enabled and self.config.save_output:
            self.write('llm_error', call_id, error_code=code)

    def close(self):
        """关闭并移除所有日志处理器。"""
        with self.lock:
            if self.logger:
                for handler in list(self.logger.handlers):
                    handler.close()
                    self.logger.removeHandler(handler)
                self.logger = None
