from typing import Literal
from pydantic import BaseModel, ConfigDict, Field, model_validator

CodingType = Literal['disease', 'procedure']

class CodingRequest(BaseModel):
    text: str = Field(min_length=1, max_length=20000)
    coding_type: Literal['disease', 'procedure', 'auto'] = 'auto'
    source_version: str | None = Field(None, max_length=100)
    top_k: int = Field(5, ge=1, le=30)
    enable_rerank: bool = True
    enable_llm: bool = True
    return_candidates: bool = True
    debug: bool = False

class RecommendRequest(CodingRequest):
    return_candidates: bool = False
    include_retrieval: bool = False
    include_sources: bool = False


class MedicalExtractRequest(BaseModel):
    text: str = Field(min_length=1, max_length=20000)

class BatchRequest(BaseModel):
    items: list[CodingRequest] = Field(min_length=1, max_length=100)

class ImportRequest(BaseModel):
    path: str
    source_version: str = Field(min_length=1, max_length=100)
    mode: Literal['incremental', 'replace'] = 'incremental'

class RebuildRequest(BaseModel):
    source_version: str | None = None
    coding_type: Literal['disease', 'procedure', 'all'] = 'all'
    incremental: bool = True

class Decision(BaseModel):
    model_config = ConfigDict(extra='forbid')
    code: str | None
    candidate_id: str | None = None
    status: Literal['recommended', 'need_review', 'no_match', 'no_target']
    reason: str = Field(min_length=1)
    evidence: list[str]
    missing_information: list[str]

    @model_validator(mode='after')
    def coherent_selection(self):
        if (self.code is None) != (self.candidate_id is None):
            raise ValueError('code and candidate_id must both be set or both be null')
        if self.status in ('no_match', 'no_target') and self.code is not None:
            raise ValueError('no_match/no_target cannot contain a selected code')
        return self

class Target(BaseModel):
    scope_text: str | None = None
    model_config = ConfigDict(extra='forbid')
    text: str = Field(min_length=1)
    coding_type: CodingType
    source_span: str | None = None
    context_queries: tuple[str, ...] = ()

class BatchDecisionItem(BaseModel):
    """Six-field wire contract. Clinical fields are resolved by the backend."""
    model_config = ConfigDict(extra='forbid')
    reference_id: str = Field(min_length=1, strict=True)
    candidate_id: str | None = Field(strict=True, min_length=1)
    input_text: str = Field(min_length=1)
    status: Literal['recommended', 'need_review', 'no_match', 'no_target']
    reason: str = Field(min_length=1, max_length=160)
    missing_information: list[str]

    @model_validator(mode='after')
    def coherent_selection(self):
        if self.status == 'recommended' and self.candidate_id is None:
            raise ValueError('recommended requires candidate_id')
        if self.status in ('no_match', 'no_target') and self.candidate_id is not None:
            raise ValueError('no_match/no_target requires null candidate_id')
        return self

class BatchDecisions(BaseModel):
    model_config = ConfigDict(extra='forbid')
    results: list[BatchDecisionItem] = Field(min_length=1,max_length=30)
