import json
import copy
from pydantic import BaseModel,ConfigDict,ValidationError
from app.models.schemas import BatchDecisions
from app.prompts.coding_prompt import SYSTEM
from app.services.model_client import ModelHTTP
from app.services.text import evidence_key
from app.core.errors import ServiceError
from app.services.llm_request_log import LLMRequestLogger

def parse_json(content,schema):
    text=content.strip()
    if text.startswith('```'): text=text.split('\n',1)[1].rsplit('```',1)[0].strip()
    payload=json.loads(text)
    if schema is BatchDecisions and isinstance(payload,list):
        payload={'results':payload}
    return schema.model_validate(payload)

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
        payload_refs = []
        catalog = {}
        for reference in references:
            candidate_ids = []
            for row in reference['candidates']:
                candidate_ids.append(row['id'])
                catalog.setdefault(row['id'], {'candidate_id': row['id'], 'clinical_name': row['clinical_name']})
            payload_refs.append({
                'reference_id': reference['reference_id'],
                'source_text': reference['source_text'],
                'coding_type': reference['coding_type'],
                'candidate_ids': candidate_ids,
            })
        payload = {'text': text, 'references': payload_refs, 'candidate_catalog': list(catalog.values())}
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
        all_candidates = [*payload['candidate_catalog'], *payload.get('whole_text_candidates', ())]
        short_ids = {stable_id: str(i) for i, stable_id in enumerate(
            dict.fromkeys(row['candidate_id'] for row in all_candidates), 1
        )}
        stable_ids_by_short_id = {short_id: stable_id for stable_id, short_id in short_ids.items()}
        for row in all_candidates:
            row['candidate_id'] = short_ids[row['candidate_id']]
        for ref in payload_refs:
            for field in ('candidate_ids', 'excluded_whole_candidate_ids'):
                if field in ref:
                    ref[field] = [short_ids[cid] for cid in ref[field]]
        result=self.structured_once(SYSTEM,payload,BatchDecisions)
        allowed={r['reference_id']:r for r in references}
        seen=set()
        for item in result.results:
            reference=allowed.get(item.reference_id)
            if reference is None:
                raise ServiceError('llm_reference_mismatch','模型返回未知参考组或编码类型不符')
            group_source = reference['source_text']
            evidence = evidence_key(item.input_text).strip()
            if not evidence or not group_source or evidence not in evidence_key(text) or evidence not in evidence_key(group_source):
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
            identity=(reference['coding_type'],item.input_text,item.candidate_id)
            if identity in seen: raise ServiceError('duplicate_llm_target','模型重复输出同一目标')
            seen.add(identity)
            if item.status=='recommended' and item.missing_information: item.status='need_review'
        return result.results

    def probe(self):
        class Probe(BaseModel):
            model_config=ConfigDict(extra='forbid')
            status: str
        return self.structured_once('只输出JSON {"status":"ok"}。',{'text':'模型健康检查'},Probe).model_dump()
