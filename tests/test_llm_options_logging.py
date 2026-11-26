import copy
import json
import httpx
import pytest
from app.core.config import LLMRequestLogConfig
from app.core.errors import ServiceError
from app.core.logging import request_id
from app.models.schemas import BatchDecisions
from app.services.llm import LLMService

def service(settings,handler):
    settings.llm.base_url='http://llm.test/v1'
    settings.llm.model='test-model'
    settings.llm.api_key='test-only-llm-secret'
    return LLMService(settings.llm,httpx.Client(transport=httpx.MockTransport(handler)))

def response():
    return {'choices':[{'message':{'content':'{"status":"ok"}','reasoning_content':'模型服务返回的原始推理字段'}}],'usage':{'completion_tokens':10}}

@pytest.mark.parametrize('thinking',[True,False,None])
def test_thinking_option_reaches_actual_http_body(settings,thinking):
    settings.llm.extra_body={}
    settings.llm.enable_thinking=thinking
    calls=[]
    def handler(request):
        body=json.loads(request.content);calls.append(body)
        if thinking is None: assert 'enable_thinking' not in body
        else: assert body['enable_thinking'] is thinking
        return httpx.Response(200,json=response())
    s=service(settings,handler)
    try: assert s.probe()=={'status':'ok'} and len(calls)==1
    finally: s.close()

def test_nested_thinking_parameter_preserves_model_params(settings):
    settings.llm.enable_thinking=False
    settings.llm.thinking_parameter='chat_template_kwargs.enable_thinking'
    settings.llm.model_params={'chat_template_kwargs':{'enable_thinking':True,'other':7},'nested':{'value':[1,2]}}
    before=copy.deepcopy(settings.llm.model_params)
    s=service(settings,lambda request:httpx.Response(200,json=response()))
    try:
        body=s.request_body('JSON',{'text':'x'},BatchDecisions)
        assert body['chat_template_kwargs']=={'enable_thinking':False,'other':7}
        assert settings.llm.model_params==before
    finally: s.close()

@pytest.mark.parametrize('mode',['json_object','json_schema','text','none',{'type':'json_object','custom':1}])
def test_reply_format_modes(settings,mode):
    settings.llm.response_format=mode
    def handler(request):
        body=json.loads(request.content)
        if mode=='none': assert 'response_format' not in body
        elif mode=='json_schema':
            assert body['response_format']['type']=='json_schema'
            assert body['response_format']['json_schema']['strict']
            assert 'schema' in body['response_format']['json_schema']
        elif isinstance(mode,dict): assert body['response_format']==mode
        else: assert body['response_format']=={'type':mode}
        return httpx.Response(200,json=response())
    s=service(settings,handler)
    try: assert s.probe()['status']=='ok'
    finally: s.close()

def test_legacy_structured_output_used_only_if_new_format_null(settings):
    settings.llm.response_format=None;settings.llm.structured_output=True
    s=service(settings,lambda request:httpx.Response(200,json=response()))
    try:
        assert s.request_body('JSON',{},BatchDecisions)['response_format']['type']=='json_schema'
        settings.llm.response_format='text'
        assert s.request_body('JSON',{},BatchDecisions)['response_format']=={'type':'text'}
    finally: s.close()

@pytest.mark.parametrize('save_input,save_output',[(True,True),(True,False),(False,True),(False,False)])
def test_log_switches_capture_transmitted_input_and_raw_response(settings,tmp_path,save_input,save_output):
    path=tmp_path/'llm.jsonl'
    settings.llm.request_logging=LLMRequestLogConfig(enabled=True,save_input=save_input,save_output=save_output,path=str(path))
    raw=json.dumps(response(),ensure_ascii=False)
    s=service(settings,lambda request:httpx.Response(200,text=raw))
    token=request_id.set('trace-log-test')
    try: s.probe()
    finally: s.close();request_id.reset(token)
    if not save_input and not save_output: assert not path.exists();return
    events=[json.loads(line) for line in path.read_text(encoding='utf-8').splitlines()]
    assert [e['stage'] for e in events]==(['llm_request'] if save_input else [])+(['llm_response'] if save_output else [])
    assert all(e['request_id']=='trace-log-test' for e in events)
    assert len({e['call_id'] for e in events})==1
    if save_input:
        payload=events[0]['payload']
        assert payload['messages'][1]['content']=='{"text": "模型健康检查"}'
        assert payload['model']=='test-model'
    if save_output: assert events[-1]['raw_response']==raw
    assert 'test-only-llm-secret' not in path.read_text(encoding='utf-8')

def test_logs_disabled_by_default_do_not_create_file(settings,tmp_path):
    path=tmp_path/'off.jsonl'
    settings.llm.request_logging=LLMRequestLogConfig(path=str(path))
    s=service(settings,lambda request:httpx.Response(200,json=response()))
    try: s.probe()
    finally: s.close()
    assert not path.exists()

@pytest.mark.parametrize('status,raw',[(200,'not valid JSON'),(500,'{"error":"upstream failed"}')])
def test_raw_error_output_is_saved_before_parsing_and_not_retried(settings,tmp_path,status,raw):
    path=tmp_path/'failed.jsonl'
    settings.llm.request_logging=LLMRequestLogConfig(enabled=True,path=str(path))
    calls=[]
    def handler(request): calls.append(1);return httpx.Response(status,text=raw)
    s=service(settings,handler)
    try:
        with pytest.raises(ServiceError): s.probe()
    finally: s.close()
    events=[json.loads(line) for line in path.read_text(encoding='utf-8').splitlines()]
    assert len(calls)==1
    assert next(e for e in events if e['stage']=='llm_response')['raw_response']==raw

def test_credentials_redacted_but_requested_text_and_model_output_retained(settings,tmp_path):
    path=tmp_path/'redacted.jsonl'
    settings.llm.request_logging=LLMRequestLogConfig(enabled=True,path=str(path))
    settings.llm.model_params={'api_key':'nested-secret','extra':{'password':'password-secret'}}
    raw=json.dumps({'choices':[{'message':{'content':'{"status":"ok"}','reasoning_content':'test-only-llm-secret'}}],
                    'error_metadata':{'api_key':'other-secret'}},ensure_ascii=False)
    s=service(settings,lambda request:httpx.Response(200,text=raw))
    try: s.probe()
    finally: s.close()
    content=path.read_text(encoding='utf-8')
    assert all(secret not in content for secret in ['test-only-llm-secret','nested-secret','password-secret','other-secret'])
    assert '[REDACTED]' in content and '模型健康检查' in content

def test_log_write_failure_never_dumps_record_or_interrupts_request(settings,tmp_path,capsys):
    blocker=tmp_path/'file';blocker.write_text('not a directory')
    settings.llm.request_logging=LLMRequestLogConfig(enabled=True,path=str(blocker/'log.jsonl'))
    s=service(settings,lambda request:httpx.Response(200,json=response()))
    try: assert s.probe()['status']=='ok'
    finally: s.close()
    captured=capsys.readouterr()
    assert 'test-only-llm-secret' not in captured.err and '模型健康检查' not in captured.err
