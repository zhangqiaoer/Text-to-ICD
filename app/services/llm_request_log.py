"""Opt-in LLM payload logging, separate from normal metadata-only application logs."""
import json
import logging
import re
import threading
import uuid
from pathlib import Path
from logging.handlers import TimedRotatingFileHandler
from app.core.config import ROOT
from app.core.logging import JSONFormatter,event

class SafeRotatingHandler(TimedRotatingFileHandler):
    def handleError(self,record):
        # Standard logging prints record.msg to stderr on failures; it may contain a medical record.
        raise OSError('LLM payload log write failed')

class LLMRequestLogger:
    def __init__(self,config,secrets=()):
        self.config=config
        self.secrets=tuple(s for s in secrets if s)
        self.lock=threading.RLock()
        self.logger=None

    def redact_text(self,text):
        for secret in self.secrets:
            text=text.replace(secret,'[REDACTED]')
        text=re.sub(r'(?i)Bearer\s+[^\s"\'\\<>]+','Bearer [REDACTED]',text)
        text=re.sub(r'(?i)("(?:authorization|api[_-]?key|access_token|password|secret|token)"\s*:\s*)"(?:\\.|[^"\\])*"',r'\1"[REDACTED]"',text)
        return text

    def sanitize(self,value):
        if isinstance(value,dict):
            result={}
            for key,item in value.items():
                normalized=str(key).lower().replace('-','_')
                sensitive=normalized in ('authorization','apikey','api_key','access_token','password','secret','token') or normalized.endswith(('_api_key','_password','_secret'))
                result[key]='[REDACTED]' if sensitive else self.sanitize(item)
            return result
        if isinstance(value,(list,tuple)): return [self.sanitize(v) for v in value]
        if isinstance(value,str): return self.redact_text(value)
        return value

    def write(self,stage,call_id,**fields):
        try:
            with self.lock:
                if self.logger is None:
                    path=Path(self.config.path)
                    if not path.is_absolute(): path=ROOT/path
                    path.parent.mkdir(parents=True,exist_ok=True)
                    handler=SafeRotatingHandler(path,when='midnight',backupCount=self.config.retention_days,encoding='utf-8',delay=True)
                    handler.setFormatter(JSONFormatter())
                    self.logger=logging.Logger('icd.llm_io.'+uuid.uuid4().hex,level=logging.INFO)
                    self.logger.propagate=False
                    self.logger.addHandler(handler)
                self.logger.info(self.sanitize({'stage':stage,'call_id':call_id,**fields}))
        except Exception as exc:
            # Logging failure does not cause a second model request or disclose the record to stderr.
            event('llm_io_log_failed',error_type=type(exc).__name__)

    def request(self,payload,attempt):
        call_id=str(uuid.uuid4())
        if self.config.enabled and self.config.save_input:
            self.write('llm_request',call_id,attempt=attempt,payload=payload)
        return call_id

    def response(self,call_id,response):
        if self.config.enabled and self.config.save_output:
            # Capture the HTTP response before status checks or JSON/business validation.
            self.write('llm_response',call_id,http_status=response.status_code,raw_response=response.text)

    def error(self,call_id,code):
        if self.config.enabled and self.config.save_output:
            self.write('llm_error',call_id,error_code=code)

    def close(self):
        with self.lock:
            if self.logger:
                for handler in list(self.logger.handlers):
                    handler.close();self.logger.removeHandler(handler)
                self.logger=None
