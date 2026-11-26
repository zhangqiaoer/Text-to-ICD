import yaml
import pytest
from app.core.config import get_settings, ROOT, Settings

def test_optional_explicit_environment_references(monkeypatch,tmp_path):
    raw=yaml.safe_load((ROOT/'config/config.yaml').read_text(encoding='utf-8'))
    raw['llm'].update(base_url='${LLM_BASE_URL}',model='${LLM_MODEL}',api_key='${LLM_API_KEY}')
    path=tmp_path/'env.yaml'
    path.write_text(yaml.safe_dump(raw,allow_unicode=True),encoding='utf-8')
    monkeypatch.setenv('ICD_CONFIG',str(path))
    for var in ('LLM_BASE_URL','LLM_MODEL','LLM_API_KEY'): monkeypatch.delenv(var,raising=False)
    monkeypatch.setenv('LOCAL_BASE_URL','http://local/v1')
    monkeypatch.setenv('LOCAL_MODEL','local-model')
    monkeypatch.setenv('LOCAL_API_KEY','test-only-secret')
    get_settings.cache_clear()
    try:
        c=get_settings()
        assert c.llm.base_url=='http://local/v1' and c.llm.model=='local-model'
        assert c.llm.api_key=='test-only-secret'
        assert 'test-only-secret' not in repr(c.llm)
        monkeypatch.setenv('LLM_MODEL','priority-model')
        get_settings.cache_clear()
        assert get_settings().llm.model=='priority-model'
    finally: get_settings.cache_clear()

def test_direct_yaml_values_take_effect_without_environment_override(monkeypatch,tmp_path):
    raw=yaml.safe_load((ROOT/'config/config.yaml').read_text(encoding='utf-8'))
    for name in ('llm','embedding','reranker'):
        raw[name].update(base_url=f'http://{name}.test/v1',model=f'{name}-model',api_key=f'{name}-test-secret')
    raw['milvus'].update(mode='remote',remote={'uri':'http://milvus.test:19530','token':'milvus-test-secret','db_name':'custom','secure':False,'timeout':3})
    path=tmp_path/'direct.yaml'
    path.write_text(yaml.safe_dump(raw,allow_unicode=True),encoding='utf-8')
    monkeypatch.setenv('ICD_CONFIG',str(path))
    for name in ('LLM_BASE_URL','LOCAL_BASE_URL','LLM_MODEL','LOCAL_MODEL','LLM_API_KEY','LOCAL_API_KEY','EMBEDDING_API_KEY','RERANKER_API_KEY','MILVUS_TOKEN'):
        monkeypatch.setenv(name,'must-not-override-yaml')
    get_settings.cache_clear()
    try:
        c=get_settings()
        for name in ('llm','embedding','reranker'):
            section=getattr(c,name)
            assert section.base_url==f'http://{name}.test/v1'
            assert section.model==f'{name}-model'
            assert section.api_key==f'{name}-test-secret'
        assert c.milvus['remote']['token']=='milvus-test-secret'
        assert 'milvus-test-secret' not in repr(c)
    finally: get_settings.cache_clear()

@pytest.mark.parametrize('mode,field',[('local','local_path'),('remote','remote')])
def test_missing_milvus_connection_rejected(settings,mode,field):
    raw=settings.model_dump()
    raw['milvus']['mode']=mode
    raw['milvus'][field]='' if mode=='local' else {'uri':''}
    with pytest.raises(ValueError): Settings.model_validate(raw)
