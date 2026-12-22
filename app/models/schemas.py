"""HTTP 接口请求体、内部选码目标与 LLM 决策契约的 Pydantic 数据模型。"""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

CodingType = Literal['disease', 'procedure']


class CodingRequest(BaseModel):
    """通用编码/检索请求体。"""

    text: str = Field(min_length=1, max_length=20000)
    coding_type: Literal['disease', 'procedure', 'auto'] = 'auto'
    source_version: str | None = Field(None, max_length=100)
    top_k: int = Field(5, ge=1, le=30)
    enable_rerank: bool = True
    enable_llm: bool = True
    return_candidates: bool = True
    debug: bool = False


class RecommendRequest(CodingRequest):
    """前端推荐接口精简请求体，默认关闭候选/检索/来源详情字段。"""

    return_candidates: bool = False
    include_retrieval: bool = False
    include_sources: bool = False


class MedicalExtractRequest(BaseModel):
    """医疗术语抽取接口请求体（保留备用）。"""

    text: str = Field(min_length=1, max_length=20000)


class BatchRequest(BaseModel):
    """批量编码请求体。"""

    items: list[CodingRequest] = Field(min_length=1, max_length=100)


class ImportRequest(BaseModel):
    """Excel 编码数据导入请求体。"""

    path: str
    source_version: str = Field(min_length=1, max_length=100)
    mode: Literal['incremental', 'replace'] = 'incremental'


class RebuildRequest(BaseModel):
    """向量/检索索引重建请求体。"""

    source_version: str | None = None
    coding_type: Literal['disease', 'procedure', 'all'] = 'all'
    incremental: bool = True


class Decision(BaseModel):
    """内部单条选码决策结果，校验 code 与 candidate_id 一致性。"""

    model_config = ConfigDict(extra='forbid')
    code: str | None
    candidate_id: str | None = None
    status: Literal['recommended', 'need_review', 'no_match', 'no_target']
    reason: str = Field(min_length=1)
    evidence: list[str]
    missing_information: list[str]

    @model_validator(mode='after')
    def coherent_selection(self):
        """确保 code 与 candidate_id 成对出现，且无匹配/无目标状态不携带编码。"""
        if (self.code is None) != (self.candidate_id is None):
            raise ValueError('code and candidate_id must both be set or both be null')
        if self.status in ('no_match', 'no_target') and self.code is not None:
            raise ValueError('no_match/no_target cannot contain a selected code')
        return self


class Target(BaseModel):
    """规则切分或上下文组合后的单个编码目标描述。"""

    scope_text: str | None = None
    model_config = ConfigDict(extra='forbid')
    text: str = Field(min_length=1)
    coding_type: CodingType
    source_span: str | None = None
    context_queries: tuple[str, ...] = ()


class BatchDecisionItem(BaseModel):
    """LLM 批量选码六字段输出契约；临床编码细节由后端根据 candidate_id 回填。"""

    model_config = ConfigDict(extra='forbid')
    reference_id: str = Field(min_length=1, strict=True)
    candidate_id: str | None = Field(strict=True, min_length=1)
    input_text: str = Field(min_length=1)
    status: Literal['recommended', 'need_review', 'no_match', 'no_target']
    reason: str = Field(min_length=1, max_length=160)
    missing_information: list[str]

    @model_validator(mode='after')
    def coherent_selection(self):
        """校验推荐状态必有 candidate_id，无匹配/无目标状态必为 null。"""
        if self.status == 'recommended' and self.candidate_id is None:
            raise ValueError('recommended requires candidate_id')
        if self.status in ('no_match', 'no_target') and self.candidate_id is not None:
            raise ValueError('no_match/no_target requires null candidate_id')
        return self


class BatchDecisions(BaseModel):
    """LLM 批量选码响应根对象。"""

    model_config = ConfigDict(extra='forbid')
    results: list[BatchDecisionItem] = Field(min_length=1, max_length=30)
