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


def test_explicit_extract_endpoint_remains_available(settings, repo, monkeypatch):
    services = Services(settings)
    monkeypatch.setattr(services.medical_extractor, 'extract',
                        lambda *args: MedicalExtraction(disease=['2型糖尿病'], operation=[]))
    with TestClient(create_app(settings, services)) as client:
        response = client.post('/api/v1/coding/extract', headers={'X-API-Key': 'user'},
                               json={'text': '2型糖尿病'})
    assert response.status_code == 200
    assert response.json() == {'disease': ['2型糖尿病'], 'operation': []}
