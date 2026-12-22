"""LLM 选码服务封装：支持批量结构化 JSON 决策、短 ID 映射、模式校验与健康探测。"""

import json
import copy
from pydantic import BaseModel,ConfigDict,ValidationError
from app.models.schemas import BatchDecisionItem, BatchDecisions
from app.prompts.coding_prompt import SYSTEM
from app.services.model_client import ModelHTTP
from app.services.text import evidence_key, normalize, split_targets
from app.core.logging import event
from app.core.errors import ServiceError
from app.services.llm_request_log import LLMRequestLogger

def parse_json(content,schema):
    text=content.strip()
    if text.startswith('```'): text=text.split('\n',1)[1].rsplit('```',1)[0].strip()
    payload=json.loads(text)
    if schema is BatchDecisions and isinstance(payload,list):
        payload={'results':payload}
    try:
        return schema.model_validate(payload)
    except ValidationError:
        if schema is not BatchDecisions or not isinstance(payload, dict) or set(payload) != {'results'}:
            raise
        rows = payload['results']
        max_rows = BatchDecisions.model_json_schema()['properties']['results']['maxItems']
        if not isinstance(rows, list) or not 1 <= len(rows) <= max_rows:
            raise
        valid = []
        for row in rows:
            try:
                valid.append(BatchDecisionItem.model_validate(row))
            except ValidationError:
                event('llm_decision_rejected', code='invalid_llm_row')
        return BatchDecisions(results=valid)

class LLMService(ModelHTTP):
    def __init__(self,config,client=None):
        super().__init__(config,client)
        self.audit=LLMRequestLogger(config.request_logging,secrets=(config.api_key,))

    def request_body(self,system,payload,schema):
        body=copy.deepcopy(self.config.model_params)
        # Legacy vendor controls remain readable, but new configurations use extra_body.
        if self.config.enable_thinking is not None:
            path=self.config.thinking_parameter.split('.')
            if any(not part for part in path) or path[0] in ('model','messages','temperature','max_tokens','response_format','stream'):
                raise ServiceError('invalid_thinking_parameter','thinking_parameter 必须是独立模型参数或嵌套路径',422)
            current=body
            for key in path[:-1]:
                if key not in current: current[key]={}
                if not isinstance(current[key],dict): raise ServiceError('invalid_thinking_parameter','思考参数的父路径必须为对象',422)
                current=current[key]
            current[path[-1]]=self.config.enable_thinking
        # Like the OpenAI SDK, extra_body is expanded into the HTTP JSON body once.
        # It is not sent as a nested "extra_body" field. Standard fields stay authoritative.
        body.update(copy.deepcopy(self.config.extra_body))
        body.update(model=self.config.model,temperature=self.config.temperature,max_tokens=self.config.max_tokens,
                    messages=[{'role':'system','content':system},{'role':'user','content':json.dumps(payload,ensure_ascii=False)}])
        mode=self.config.response_format
        if mode is None:
            legacy='structured_output' in self.config.model_fields_set or 'response_format' not in self.config.model_fields_set
            mode=('json_schema' if self.config.structured_output else 'json_object') if legacy else 'none'
        if isinstance(mode,dict):
            body['response_format']=copy.deepcopy(mode)
            if mode.get('type')=='json_schema' and 'json_schema' not in mode:
                body['response_format']['json_schema']={'name':schema.__name__,'strict':True,'schema':schema.model_json_schema()}
        elif mode=='none': body.pop('response_format',None)
        elif mode=='json_schema':
            body['response_format']={'type':'json_schema','json_schema':{'name':schema.__name__,'strict':True,'schema':schema.model_json_schema()}}
        else: body['response_format']={'type':mode}
        return body

    def structured_once(self,system,payload,schema):
        body=self.request_body(system,payload,schema)
        # One HTTP request per coding operation, including invalid JSON/failure cases.
        data=self.post('/chat/completions',body,max_retries=0)
        try: return parse_json(data['choices'][0]['message']['content'],schema)
        except (KeyError,IndexError,TypeError,ValueError,ValidationError):
            raise ServiceError('invalid_llm_json','模型输出不符合批量临床编码 JSON Schema；未追加模型调用')

    def decide_many(self,text,references):
        if not references: raise ServiceError('empty_references','没有检索参考，不调用 LLM',422)
        # The model sees clinical names and request-local IDs only.
        payload_refs = [{
            'reference_id': reference['reference_id'],
            'source_text': reference['source_text'],
            'coding_type': reference['coding_type'],
            **({'focus_text': reference['focus_text']} if reference.get('focus_text') else {}),
            'candidates': [{'candidate_id': row['id'], 'clinical_name': row['clinical_name']}
                           for row in reference['candidates']],
        } for reference in references]
        payload = {'text': text, 'references': payload_refs}
        whole_catalog = {}
        whole_order = {}
        for source in references:
            for row in source.get('whole_candidates', ()):
                whole_order[row['id']] = row.get('whole_pool_rank', 0)
                whole_catalog.setdefault(row['id'], {
                    'candidate_id': row['id'], 'clinical_name': row['clinical_name'],
                    'coding_type': row['coding_type'],
                })
        if whole_catalog:
            payload['whole_text_candidates'] = sorted(
                whole_catalog.values(), key=lambda row: whole_order[row['candidate_id']]
            )
            whole_ids_by_type = {}
            for row in whole_catalog.values():
                whole_ids_by_type.setdefault(row['coding_type'], []).append(row['candidate_id'])
            for ref, source in zip(payload_refs, references):
                allowed_whole = {row['id'] for row in source.get('whole_candidates', ())}
                excluded = [cid for cid in whole_ids_by_type.get(ref['coding_type'], ())
                            if cid not in allowed_whole]
                if excluded:
                    ref['excluded_whole_candidate_ids'] = excluded
        all_candidates = [row for ref in payload_refs for row in ref['candidates']]
        all_candidates.extend(payload.get('whole_text_candidates', ()))
        short_ids = {stable_id: str(i) for i, stable_id in enumerate(
            dict.fromkeys(row['candidate_id'] for row in all_candidates), 1
        )}
        stable_ids_by_short_id = {short_id: stable_id for stable_id, short_id in short_ids.items()}
        for row in all_candidates:
            row['candidate_id'] = short_ids[row['candidate_id']]
        for ref in payload_refs:
            if 'excluded_whole_candidate_ids' in ref:
                ref['excluded_whole_candidate_ids'] = [
                    short_ids[cid] for cid in ref['excluded_whole_candidate_ids']
                ]
        result=self.structured_once(SYSTEM,payload,BatchDecisions)
        allowed={r['reference_id']:r for r in references}
        spans = [target.source_span for target in split_targets(normalize(text), 'auto', text)]
        spans.extend(reference['source_text'] for reference in references)
        evidence_keys = [evidence_key(span) for span in dict.fromkeys(spans) if span]
        original_key = evidence_key(text)
        seen = set()
        accepted = []
        first_error = None
        for item in result.results:
            try:
                reference=allowed.get(item.reference_id)
                if reference is None:
                    raise ServiceError('llm_reference_mismatch','模型返回未知参考组或编码类型不符')
                evidence = evidence_key(item.input_text).strip()
                if not evidence or evidence not in original_key or not any(evidence in key for key in evidence_keys):
                    raise ServiceError('invalid_extraction_evidence','编码目标不是对应原文片段的连续内容')
                if item.candidate_id is not None:
                    stable_id = stable_ids_by_short_id.get(item.candidate_id)
                    if stable_id is None:
                        raise ServiceError('llm_outside_candidates','模型返回未知候选ID')
                    item.candidate_id = stable_id
                    eligible = [*reference['candidates'], *reference.get('whole_candidates', ())]
                    chosen = next((c for c in eligible if c['id'] == item.candidate_id), None)
                    if chosen is None:
                        raise ServiceError('llm_outside_candidates','模型返回的候选ID不属于对应参考组')
                    identical_names = [c for c in eligible if c['clinical_name'] == chosen['clinical_name']]
                    if len({c['id'] for c in identical_names}) > 1 and item.status == 'recommended':
                        item.status = 'need_review'
                        item.reason = (item.reason + '；多个候选名称相同，需核实具体记录')[:160]
                identity=(item.reference_id, evidence, item.candidate_id)
                if identity in seen: raise ServiceError('duplicate_llm_target','模型重复输出同一目标')
                seen.add(identity)
                if item.status=='recommended' and item.missing_information: item.status='need_review'
                accepted.append(item)
            except ServiceError as exc:
                first_error = first_error or exc
                event('llm_decision_rejected', code=exc.code, reference_id=item.reference_id)
        if not accepted and first_error:
            raise first_error
        return accepted

    def probe(self):
        class Probe(BaseModel):
            model_config=ConfigDict(extra='forbid')
            status: str
        return self.structured_once('只输出JSON {"status":"ok"}。',{'text':'模型健康检查'},Probe).model_dump()
