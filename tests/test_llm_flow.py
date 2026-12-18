import json
import httpx
from app.services.llm import LLMService
from app.services.retrieval import RetrievalService
from app.services.coding import CodingService
from app.models.schemas import CodingRequest
from tests.test_retrieval import Reranker

def test_full_llm_flow_exact_insurance_and_evidence(settings,repo):
    settings.llm.base_url='http://model/v1'
    settings.llm.model='medical'
    seen=[]
    def handler(request):
        data=json.loads(request.content)
        seen.append(data)
        payload=json.loads(data['messages'][1]['content'])
        assert payload['references']
        assert all(set(c)=={'candidate_id','clinical_name'} for ref in payload['references'] for c in ref['candidates'])
        assert 'insurance' not in json.dumps(payload)
        chosen=next(c for ref in payload['references'] for c in ref['candidates'] if c['clinical_name']=='2型糖尿病')
        result={'results':[{'candidate_id':chosen['candidate_id'],'reference_id':'0:disease','input_text':'2型糖尿病','status':'recommended','reason':'原文明确诊断','missing_information':[]}]}
        return httpx.Response(200,json={'choices':[{'message':{'content':json.dumps(result)}}]})
    llm=LLMService(settings.llm,httpx.Client(transport=httpx.MockTransport(handler)))
    class Vector:
        def search(self,*args): return []
    coding=CodingService(settings,repo,RetrievalService(settings,repo,Vector(),Reranker()),llm)
    result=coding.run(CodingRequest(text='诊断为2型糖尿病',enable_llm=True))
    row=result['results'][0]
    assert len(seen)==1
    assert row['recommendation']['status']=='recommended'
    assert row['clinical']['code']=='E11.900x001'
    assert row['insurance']['code']=='E11.900'
    chosen=next(c for c in row['candidates'] if c['clinical_name']=='2型糖尿病')
    assert chosen['insurance']==row['insurance']
    assert row['sources'][0]['row_number']==4
    llm.close()
