import json
import httpx
import pytest
import yaml
from pydantic import ValidationError
from app.core.config import ModelConfig,Settings,config_error_message
from app.models.schemas import BatchDecisions
from app.services.llm import LLMService
from tools import run_api

def test_openai_compatible_fields_and_extra_body_are_sent_in_one_request(settings):
    settings.llm.extra_body={'enable_thinking':False,'custom_provider_option':{'values':[1,2]}}
    settings.llm.response_format={'type':'json_object'}
    settings.llm.base_url='http://llm/v1';settings.llm.model='test'
    calls=[]
    def handler(request):
        body=json.loads(request.content);calls.append(body)
        assert body['enable_thinking'] is False
        assert body['custom_provider_option']=={'values':[1,2]}
        assert body['response_format']=={'type':'json_object'}
        assert not {'extra_body','model_params','request_logging','structured_output','thinking_parameter'} & body.keys()
        return httpx.Response(200,json={'choices':[{'message':{'content':'{"status":"ok"}'}}]})
    s=LLMService(settings.llm,httpx.Client(transport=httpx.MockTransport(handler)))
    try: assert s.probe()['status']=='ok' and len(calls)==1
    finally: s.close()

def test_new_extra_body_overrides_legacy_vendor_options_without_mutation(settings):
    settings.llm.enable_thinking=True
    settings.llm.extra_body={'enable_thinking':False,'chat_template_kwargs':{'test_flag':1}}
    settings.llm.model_params={'enable_thinking':True,'legacy_option':7}
    s=LLMService(settings.llm)
    try:
        body=s.request_body('JSON',{},BatchDecisions)
        assert body['enable_thinking'] is False and body['legacy_option']==7
        body['chat_template_kwargs']['test_flag']=2
        assert settings.llm.extra_body['chat_template_kwargs']['test_flag']==1
    finally: s.close()

def test_new_null_format_omits_field_and_schema_object_is_generated():
    config=ModelConfig(provider='openai_compatible',response_format=None)
    s=LLMService(config)
    try:
        assert 'response_format' not in s.request_body('JSON',{},BatchDecisions)
        config.response_format={'type':'json_schema'}
        body=s.request_body('JSON',{},BatchDecisions)
        assert body['response_format']['json_schema']['schema']==BatchDecisions.model_json_schema()
        assert config.response_format=={'type':'json_schema'}
    finally: s.close()

def test_boolean_typo_startup_error_names_field_without_secrets(settings,monkeypatch):
    raw=settings.model_dump()
    raw['llm']['request_logging']['enabled']='ture'
    raw['llm']['api_key']='fake-config-secret'
    with pytest.raises(ValidationError) as caught: Settings.model_validate(raw)
    def fail(): raise caught.value
    monkeypatch.setattr(run_api,'get_settings',fail)
    with pytest.raises(SystemExit) as stopped: run_api.main([])
    message=str(stopped.value)
    assert 'llm.request_logging.enabled' in message and 'true' in message and 'false' in message
    assert 'fake-config-secret' not in message

def test_yaml_syntax_error_does_not_echo_source_secret():
    with pytest.raises(yaml.YAMLError) as caught: yaml.safe_load('api_key: ["fake-yaml-secret"')
    message=config_error_message(caught.value)
    assert 'fake-yaml-secret' not in message and 'YAML' in message

def test_check_config_does_not_start_server(settings,monkeypatch,capsys):
    monkeypatch.setattr(run_api,'get_settings',lambda:settings)
    monkeypatch.setattr(run_api.uvicorn,'run',lambda *a,**kw:pytest.fail('should not start server'))
    run_api.main(['--check-config'])
    assert 'Configuration OK' in capsys.readouterr().out
