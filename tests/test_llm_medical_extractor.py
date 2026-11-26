import json
import httpx
import pytest
from fastapi.testclient import TestClient
from app.core.errors import ServiceError
from app.services.llm import LLMService
from app.services.llm_medical_extractor import MedicalTextExtractor,MedicalExtraction,MEDICAL_EXTRACT_PROMPT
from app.services.container import Services
from app.main import create_app


def response(data):
    return httpx.Response(200,json={'choices':[{'message':{'content':json.dumps(data,ensure_ascii=False)}}]})

def test_extraction_prompt_payload_and_verbatim_validation(settings):
    settings.llm.base_url='http://model/v1';settings.llm.model='test';seen=[]
    def handler(request):
        payload=json.loads(request.content);seen.append(payload)
        return response({'disease':['2型糖尿病'],'operation':['腹腔镜胆囊切除术']})
    service=LLMService(settings.llm,httpx.Client(transport=httpx.MockTransport(handler)))
    try:
        text='2型糖尿病；腹腔镜胆囊切除术'
        result=MedicalTextExtractor(service).extract(text)
        assert result.model_dump()=={'disease':['2型糖尿病'],'operation':['腹腔镜胆囊切除术']}
        assert json.loads(seen[0]['messages'][1]['content'])=={'text':text}
        assert seen[0]['messages'][0]['content']==MEDICAL_EXTRACT_PROMPT
    finally:service.close()

def test_extraction_tolerates_markdown_escape_backslashes(settings):
    payload={'disease':['再燃性斑疹伤寒[布里尔病]'],'operation':[]}
    service=LLMService(settings.llm,httpx.Client(transport=httpx.MockTransport(lambda r:response(payload))))
    settings.llm.base_url='http://model/v1';settings.llm.model='test'
    try:
        text='• 肝胆管结石伴胆管炎\n• 再燃性斑疹伤寒\\[布里尔病\\]'
        result=MedicalTextExtractor(service).extract(text)
        assert result.disease==['再燃性斑疹伤寒[布里尔病]']
    finally:service.close()


def test_extraction_tolerates_fullwidth_brackets(settings):
    payload={'disease':['再燃性斑疹伤寒(布里尔病)'],'operation':[]}
    service=LLMService(settings.llm,httpx.Client(transport=httpx.MockTransport(lambda r:response(payload))))
    settings.llm.base_url='http://model/v1';settings.llm.model='test'
    try:
        result=MedicalTextExtractor(service).extract('再燃性斑疹伤寒（布里尔病）')
        assert result.disease==['再燃性斑疹伤寒(布里尔病)']
    finally:service.close()


@pytest.mark.parametrize('payload,disease,operation,unverified',[
 ({'disease':['不存在'],'operation':[]},['不存在'],[],['不存在']),
 ({'disease':[' 糖尿病 '],'operation':[]},['糖尿病'],[],[]),
 ({'disease':['糖尿病','糖尿病'],'operation':[]},['糖尿病'],[],[]),
 ({'disease':['糖尿病'],'operation':['糖尿病']},['糖尿病'],['糖尿病'],[]),
])
def test_extraction_cleans_flags_and_deduplicates(settings,payload,disease,operation,unverified):
    service=LLMService(settings.llm,httpx.Client(transport=httpx.MockTransport(lambda r:response(payload))))
    settings.llm.base_url='http://model/v1';settings.llm.model='test'
    try:
        result=MedicalTextExtractor(service).extract('糖尿病')
        assert result.disease==disease and result.operation==operation
        assert result.unverified==unverified
    finally:service.close()


def test_coordinated_phrase_parts_are_kept_and_flagged(settings):
    payload={'disease':['肺结核','眼睛近视'],'operation':['细菌学检查','组织学检查']}
    service=LLMService(settings.llm,httpx.Client(transport=httpx.MockTransport(lambda r:response(payload))))
    settings.llm.base_url='http://model/v1';settings.llm.model='test'
    try:
        result=MedicalTextExtractor(service).extract('肺结核，细菌学和组织学检查都没做、眼睛近视')
        assert result.disease==['肺结核','眼睛近视'] and result.operation==['细菌学检查','组织学检查']
        assert result.unverified==['细菌学检查']
    finally:service.close()


def test_independent_api_and_gradio_branch(settings,repo,monkeypatch):
    service=Services(settings)
    class FakeExtractor:
        def extract(self,text,max_targets):
            return MedicalExtraction(disease=['2型糖尿病'],operation=['腹腔镜胆囊切除术'])
    service.medical_extractor=FakeExtractor()
    # It must bypass the old segmentation AND relation-expansion logic.
    import app.services.coding as coding
    monkeypatch.setattr(coding,'split_targets',lambda *a,**k:(_ for _ in ()).throw(AssertionError('rule splitter used')))
    monkeypatch.setattr(coding,'relation_queries',lambda *a,**k:(_ for _ in ()).throw(AssertionError('rule expansion used')))
    with TestClient(create_app(settings,service)) as client:
        headers={'X-API-Key':'user'}; text='2型糖尿病；腹腔镜胆囊切除术'
        extracted=client.post('/api/v1/coding/extract',json={'text':text},headers=headers)
        assert extracted.status_code==200 and extracted.json()['operation']==['腹腔镜胆囊切除术']
        response_=client.post('/api/v1/coding/recommend-extracted',json={'text':text,'enable_llm':False},headers=headers)
        assert response_.status_code==200,response_.text
        data=response_.json()
        assert data['processing_mode']=='llm_extract'
        assert [r['coding_type'] for r in data['results']]==['disease','procedure']
        assert [r['clinical']['code'] for r in data['results']]==['E11.900x001','00.0100x001']
        assert [r['insurance']['code'] for r in data['results']]==['E11.900','00.0100']
        response_=client.post('/api/v1/coding/recommend-extracted',json={'text':text,'enable_llm':False,'coding_type':'procedure'},headers=headers)
        assert len(response_.json()['results'])==1 and response_.json()['results'][0]['coding_type']=='procedure'


def test_extraction_failure_never_uses_old_rules(settings,repo,monkeypatch):
    service=Services(settings)
    class Broken:
        def extract(self,*args):raise ServiceError('model_timeout','抽取不可用',503)
    service.medical_extractor=Broken()
    monkeypatch.setattr(service.coding,'run',lambda *a,**kw:(_ for _ in ()).throw(AssertionError('must not run')))
    with TestClient(create_app(settings,service)) as client:
        response_=client.post('/api/v1/coding/recommend-extracted',json={'text':'糖尿病'},headers={'X-API-Key':'user'})
        assert response_.status_code==503


def test_frontend_modes_send_different_paths(monkeypatch):
    import frontend.gradio_app as ui
    calls=[]
    def api(method,path,body,key):
        calls.append((path, body['coding_type']))
        return {'results':[],'processing_time_ms':0,'status':'success'}
    monkeypatch.setattr(ui,'api',api)
    ui.recommend('文本','auto',5,False,False,mode='rules')
    ui.recommend('文本','disease',5,False,False,mode='llm_extract')
    assert calls==[('/api/v1/coding/recommend','auto'),('/api/v1/coding/recommend-extracted','auto')]
