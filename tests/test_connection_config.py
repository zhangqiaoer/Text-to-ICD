import httpx
import pytest
from app.services.model_client import ModelHTTP
from app.repositories.milvus import MilvusRepository

@pytest.mark.parametrize('section,endpoint',[('llm','/chat/completions'),('embedding','/embeddings'),('reranker','')])
def test_configured_model_endpoint_and_key_reach_http(settings,section,endpoint):
    config=getattr(settings,section)
    config.base_url=f'http://{section}.test/v1'+('/rerank' if section=='reranker' else '')
    config.model='configured-model'
    config.api_key='test-only-key'
    def handle(request):
        assert str(request.url)==config.base_url+endpoint
        assert request.headers['Authorization']=='Bearer test-only-key'
        assert b'configured-model' in request.content
        return httpx.Response(200,json={'ok':True})
    model=ModelHTTP(config,httpx.Client(transport=httpx.MockTransport(handle)))
    try: assert model.post(endpoint,{'model':config.model})=={'ok':True}
    finally: model.close()

@pytest.mark.parametrize('mode',['local','remote'])
def test_milvus_connection_uses_selected_configuration(settings,repo,monkeypatch,mode):
    import pymilvus
    calls=[]
    class Client:
        def __init__(self,**kwargs): calls.append(kwargs)
        def close(self): pass
    monkeypatch.setattr(pymilvus,'MilvusClient',Client)
    settings.milvus['mode']=mode
    settings.milvus['remote']={'uri':'http://vector.test:19530','user':'test-user','password':'test-password',
                               'token':'','db_name':'medical','secure':False,'timeout':5}
    vectors=MilvusRepository(settings,repo,None)
    try:
        assert vectors.connect() is vectors.connect()
        assert len(calls)==1
        assert calls[0]==({'uri':str(settings.path(settings.milvus['local_path']))} if mode=='local' else settings.milvus['remote'])
    finally: vectors.close()
