"""Configuration paths are relative to project root, never the caller's cwd."""
import os
import re
from pathlib import Path
from functools import lru_cache
from typing import Literal
import yaml
from pydantic import BaseModel, Field, ConfigDict, ValidationError, model_validator

ROOT = Path(__file__).resolve().parents[2]

class LLMRequestLogConfig(BaseModel):
    model_config=ConfigDict(extra='forbid',hide_input_in_errors=True)
    enabled: bool = False
    save_input: bool = True
    save_output: bool = True
    path: str = Field('logs/llm_io.jsonl',min_length=1)
    retention_days: int = Field(14,ge=1)

class ModelConfig(BaseModel):
    model_config = ConfigDict(hide_input_in_errors=True)
    provider: str
    model: str = ''
    base_url: str = ''
    api_key: str = Field('',repr=False)
    timeout: float = Field(60, gt=0)
    batch_size: int = Field(32, ge=1, le=512)
    max_retries: int = Field(2, ge=0, le=5)
    dimension: int | None = Field(None, ge=1)
    revision: str = ''
    temperature: float = 0
    max_tokens: int = 2048
    structured_output: bool = False
    response_format: Literal['json_object','json_schema','text','none'] | dict | None = None
    enable_thinking: bool | None = None
    thinking_parameter: str = Field('enable_thinking',min_length=1)
    request_logging: LLMRequestLogConfig = Field(default_factory=LLMRequestLogConfig)
    model_params: dict = Field(default_factory=dict)
    extra_body: dict = Field(default_factory=dict)

class Settings(BaseModel):
    model_config = ConfigDict(extra='forbid',hide_input_in_errors=True)
    data: dict
    embedding: ModelConfig
    reranker: ModelConfig
    llm: ModelConfig
    milvus: dict = Field(repr=False)
    retrieval: dict
    security: dict
    api: dict
    ui: dict = Field(default_factory=lambda: {'host':'127.0.0.1','port':17860})
    logging: dict

    @model_validator(mode='after')
    def validate_sections(self):
        if self.milvus.get('mode') not in ('local','remote'): raise ValueError('milvus.mode must be local or remote')
        if self.milvus['mode']=='local' and not str(self.milvus.get('local_path','')).strip():
            raise ValueError('milvus.local_path is required in local mode')
        if self.milvus['mode']=='remote':
            remote=self.milvus.get('remote',{})
            if not isinstance(remote,dict) or not str(remote.get('uri','')).strip():
                raise ValueError('milvus.remote.uri is required in remote mode')
            if 'timeout' in remote and (not isinstance(remote['timeout'],(int,float)) or remote['timeout']<=0):
                raise ValueError('milvus.remote.timeout must be positive')
        if self.milvus.get('metric_type') not in ('COSINE','IP','L2'): raise ValueError('unsupported metric_type')
        if not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]{0,59}',self.milvus.get('collection_prefix','')):
            raise ValueError('invalid collection_prefix')
        for name in ('keyword_top_k','vector_top_k','fusion_top_k','rerank_top_k','rrf_k'):
            value = self.retrieval.get(name)
            if name in ('vector_top_k', 'fusion_top_k') and value is None:
                continue
            if not isinstance(value, int) or not 1 <= value <= 10000:
                raise ValueError('invalid retrieval.'+name)
        vector_threshold=self.retrieval.get('medical_text_min_vector_score')
        if vector_threshold is not None and (not isinstance(vector_threshold,(int,float)) or not 0<=vector_threshold<=1):
            raise ValueError('invalid retrieval.medical_text_min_vector_score')
        for name in ('batch_limit','max_targets','port'):
            if not isinstance(self.api.get(name),int) or self.api[name]<1: raise ValueError('invalid api.'+name)
        if not isinstance(self.ui.get('port'),int) or not 1<=self.ui['port']<=65535:
            raise ValueError('ui.port must be between 1 and 65535')
        if self.data.get('missing_primary_code','reject') not in ('reject','use_additional_code'):
            raise ValueError('invalid missing_primary_code policy')
        return self

    def path(self, value):
        p = Path(value)
        return p if p.is_absolute() else ROOT / p

@lru_cache
def get_settings():
    path = Path(os.environ.get('ICD_CONFIG', ROOT / 'config/config.yaml'))
    def expand(v):
        if isinstance(v, str):
            aliases={'LLM_BASE_URL':'LOCAL_BASE_URL','LLM_MODEL':'LOCAL_MODEL','LLM_API_KEY':'LOCAL_API_KEY'}
            def replace(m):
                return os.getenv(m[1]) or os.getenv(aliases.get(m[1],m[1])) or (m[2] or '')
            return re.sub(r'\$\{(\w+)(?::-([^}]*))?\}', replace, v)
        if isinstance(v, dict): return {k: expand(x) for k, x in v.items()}
        if isinstance(v, list): return [expand(x) for x in v]
        return v
    return Settings.model_validate(expand(yaml.safe_load(path.read_text(encoding='utf-8'))))

def api_base_url():
    """HTTP clients follow the same host/port configuration as the API launcher."""
    explicit=os.getenv('API_BASE_URL','').strip()
    if explicit: return explicit.rstrip('/')
    cfg=get_settings()
    host=os.getenv('API_HOST') or cfg.api['host']
    if host in ('0.0.0.0','::'): host='127.0.0.1'
    if ':' in host and not host.startswith('['): host='['+host+']'
    port=os.getenv('API_PORT') or cfg.api['port']
    return f'http://{host}:{port}'

def config_error_message(exc):
    """Explain fields and YAML positions without echoing secrets or raw configuration."""
    if isinstance(exc,ValidationError):
        messages=[]
        for error in exc.errors(include_input=False,include_context=False,include_url=False)[:5]:
            field='.'.join(str(x) for x in error['loc'])
            kind=error['type']
            if kind in ('bool_parsing','bool_type'): hint='必须填写 true 或 false，注意拼写，不要加引号'
            elif kind=='missing': hint='缺少必填配置'
            elif kind=='dict_type': hint='必须为对象，请检查 YAML 缩进'
            else: hint='配置值无效，请检查类型及允许的取值'
            messages.append(f'{field}: {hint}')
        return '配置校验失败：\n'+'\n'.join(messages)
    if isinstance(exc,yaml.YAMLError):
        mark=getattr(exc,'problem_mark',None)
        position=f'第 {mark.line+1} 行，第 {mark.column+1} 列' if mark else ''
        return f'配置 YAML 语法错误，{position}，请检查缩进和引号。'
    return '无法读取配置文件，请检查 ICD_CONFIG 路径及文件权限。'
