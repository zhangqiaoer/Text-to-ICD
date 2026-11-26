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
        # Explicit clinical allowlist: no insurance/mapping/provenance metadata reaches the model.
        payload_refs=[{'reference_id':r['reference_id'],'query':r['query'],'coding_type':r['coding_type'],
                       'retrieval_queries':r.get('retrieval_queries',[r['query']]),
                       'candidates':[{'candidate_id':c['id'], 'clinical_name':c['clinical_name']} for c in r['candidates']],
                       **({'target_text':r['retrieval_query']} if 'retrieval_query' in r else {}),
                       **({'search_term':r['retrieval_query'],'source_text':r['source_span']}
                          if r.get('smart') else {})} for r in references]
        system=SYSTEM+'\n参考组若提供 target_text，请围绕该组目标选码。全文用于理解上下文。'
        if any(r.get('smart') for r in references):
            system += ('\n智能编码参考组有 search_term 和 source_text，每组最多选一条。search_term 仅供查找，'
                       '原文才是临床依据，source_text 可为空，不能拿标准化名称伪造原文。尽量返回实际原文片段；'
                       '找不到时仍可按该组术语匹配候选，input_text 填该组 search_term，由后端标记来源待核对。'
                       '同一检查的阳性与(+)等价、阴性与(-)等价；阳性、阴性、未做、未证实不得互换。')
        result=self.structured_once(system,{'text':text,'references':payload_refs},BatchDecisions)
        allowed={r['reference_id']:r for r in references}
        seen=set()
        for item in result.results:
            reference=allowed.get(item.reference_id)
            if reference is None:
                raise ServiceError('llm_reference_mismatch','模型返回未知参考组或编码类型不符')
            if reference.get('smart'):
                # Don't pass the model's rewritten label off as a quote or drop a valid
                # candidate decision when the extraction did not locate a source span.
                item.input_text=reference['source_span'] or ''
            elif evidence_key(item.input_text) not in evidence_key(text) or evidence_key(item.input_text) not in evidence_key(reference['query']):
                raise ServiceError('invalid_extraction_evidence','编码目标不是对应原文段落的连续片段')
            if item.candidate_id is not None:
                chosen = next((c for c in reference['candidates'] if c['id'] == item.candidate_id), None)
                if chosen is None:
                    raise ServiceError('llm_outside_candidates','模型返回的候选ID不属于对应参考组')
                identical_names = [c for c in reference['candidates'] if c['clinical_name'] == chosen['clinical_name']]
                if len({c['id'] for c in identical_names}) > 1 and item.status == 'recommended':
                    item.status = 'need_review'
                    item.reason = (item.reason + '；多个候选名称相同，需核实具体记录')[:160]
            identity=item.reference_id if reference.get('smart') else (reference['coding_type'],item.input_text,item.candidate_id)
            if identity in seen: raise ServiceError('duplicate_llm_target','模型重复输出同一目标')
            seen.add(identity)
            if item.status=='recommended' and item.missing_information: item.status='need_review'
        return result.results

    def probe(self):
        class Probe(BaseModel):
            model_config=ConfigDict(extra='forbid')
            status: str
        return self.structured_once('只输出JSON {"status":"ok"}。',{'text':'模型健康检查'},Probe).model_dump()
