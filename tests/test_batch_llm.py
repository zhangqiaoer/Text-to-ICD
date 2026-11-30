import json
import httpx
import pytest
from app.services.llm import LLMService
from app.services.coding import CodingService
from app.services.retrieval import RetrievalService
from app.models.schemas import CodingRequest
from app.core.errors import ServiceError
from tests.test_retrieval import Reranker

def decision(ref,text,kind,code,candidate_id="candidate-1"):
    return {'candidate_id':candidate_id,'reference_id':ref,'input_text':text,'status':'recommended',
            'reason':'原文有明确依据','missing_information':[]}

@pytest.mark.parametrize('text',['诊断为2型糖尿病；已行腹腔镜胆囊切除术','诊断为2型糖尿病，已行腹腔镜胆囊切除术'])
def test_multi_disease_procedure_in_one_post_after_all_retrieval(settings,repo,text):
    settings.llm.base_url='http://llm/v1';settings.llm.model='test'
    trace=[];posts=[]
    class Vector:
        def search(self,query,kind,*args): trace.append((query,kind));return []
    def handler(request):
        posts.append(1)
        assert len(trace)==(6 if '；' in text else 4)
        body=json.loads(request.content)
        payload=json.loads(body['messages'][1]['content'])
        assert payload['text']==text
        assert 'insurance' not in json.dumps(payload)
        output=[]
        for name,kind,code in [('2型糖尿病','disease','E11.900x001'),('腹腔镜胆囊切除术','procedure','00.0100x001')]:
            ref=next(r for r in payload['references'] if r['coding_type']==kind and name in r['source_text'])
            assert any(c['clinical_name']==name and c['candidate_id'] in ref['candidate_ids'] for c in payload['candidate_catalog'])
            output.append(decision(ref['reference_id'],name,kind,code,next(c['candidate_id'] for c in payload['candidate_catalog'] if c['clinical_name']==name and c['candidate_id'] in ref['candidate_ids'])))
        return httpx.Response(200,json={'choices':[{'message':{'content':json.dumps({'results':output})}}]})
    llm=LLMService(settings.llm,httpx.Client(transport=httpx.MockTransport(handler)))
    retrieval=RetrievalService(settings,repo,Vector(),Reranker())
    try:
        result=CodingService(settings,repo,retrieval,llm).run(CodingRequest(text=text,enable_llm=True,debug=True))
        assert len(posts)==1 and len(result['results'])==2
        assert [r['insurance']['code'] for r in result['results']]==['E11.900','00.0100']
        assert all(r['recommendation']['status']=='recommended' for r in result['results'])
        assert 'llm_ms' in result['timings'] and 'target_extraction_ms' not in result['timings']
        assert all('llm_ms' not in r['timings'] for r in result['results'])
    finally: retrieval.close();llm.close()

@pytest.mark.parametrize('failure',['json','timeout','500'])
def test_llm_failure_does_not_trigger_additional_posts(settings,failure):
    settings.llm.base_url='http://llm/v1';settings.llm.model='test';settings.llm.max_retries=3
    posts=[]
    def handler(request):
        posts.append(1)
        if failure=='timeout': raise httpx.ReadTimeout('test')
        if failure=='500': return httpx.Response(500)
        return httpx.Response(200,json={'choices':[{'message':{'content':'invalid json'}}]})
    llm=LLMService(settings.llm,httpx.Client(transport=httpx.MockTransport(handler)))
    refs=[{'reference_id':'0:disease','source_text':'糖尿病','coding_type':'disease','candidates':[{'id':'candidate-1','clinical_code':'E11','clinical_name':'糖尿病','additional_code':''}]}]
    try:
        with pytest.raises(ServiceError): llm.decide_many('糖尿病',refs)
        assert len(posts)==1
    finally: llm.close()

def test_empty_retrieval_can_return_no_match(settings,repo):
    class Empty:
        def search(self,*args): return [],[],{'hybrid_recall_ms':0}
    class Never:
        def decide_many(self,text,refs):
            from app.models.schemas import BatchDecisionItem
            assert not any(ref['candidates'] or ref['whole_candidates'] for ref in refs)
            return [BatchDecisionItem(reference_id=refs[0]['reference_id'], candidate_id=None,
                input_text=text, status='no_match', reason='没有匹配候选', missing_information=[])]
    result=CodingService(settings,repo,Empty(),Never()).run(CodingRequest(text='无法匹配的文本',enable_llm=True))
    assert result['results'][0]['recommendation']['status']=='no_match'

def test_multiple_diseases_in_one_paragraph_and_missing_mapping(settings,repo):
    settings.llm.base_url='http://llm/v1';settings.llm.model='test'
    calls=[]
    def handler(request):
        calls.append(1)
        payload=json.loads(json.loads(request.content)['messages'][1]['content'])
        output=[]
        for name,code in [('2型糖尿病','E11.900x001'),('霍乱','A00.000')]:
            ref=next(r for r in payload['references'] if any(c['clinical_name']==name and c['candidate_id'] in r['candidate_ids'] for c in payload['candidate_catalog']))
            output.append(decision(ref['reference_id'],name,'disease',code,next(c['candidate_id'] for c in payload['candidate_catalog'] if c['clinical_name']==name and c['candidate_id'] in ref['candidate_ids'])))
        return httpx.Response(200,json={'choices':[{'message':{'content':json.dumps({'results':output})}}]})
    class Vector:
        def search(self,*args): return []
    llm=LLMService(settings.llm,httpx.Client(transport=httpx.MockTransport(handler)))
    r=RetrievalService(settings,repo,Vector(),Reranker())
    try:
        result=CodingService(settings,repo,r,llm).run(CodingRequest(text='诊断为2型糖尿病，霍乱',coding_type='disease'))
        assert len(calls)==1 and len(result['results'])==2
        assert result['results'][0]['insurance']['code']=='E11.900'
        assert result['results'][1]['insurance']['mapping_status']=='missing'
        assert result['results'][1]['recommendation']['status']=='need_review'
    finally: r.close();llm.close()

def test_omitted_input_paragraph_falls_back_without_a_second_call(settings,repo):
    from app.models.schemas import BatchDecisionItem
    calls=[]
    class Partial:
        def decide_many(self,*args):
            calls.append(1)
            return [BatchDecisionItem.model_validate(decision('0:disease','2型糖尿病','disease','E11.900x001',repo.exact('disease','E11.900x001','test')[0]['id']))]
    class Vector:
        def search(self,*args): return []
    r=RetrievalService(settings,repo,Vector(),Reranker())
    try:
        result=CodingService(settings,repo,r,Partial()).run(CodingRequest(text='诊断为2型糖尿病；已行腹腔镜胆囊切除术',coding_type='auto'))
        assert len(calls)==1 and len(result['results'])==2
        assert any(w['code']=='llm_target_omitted' for w in result['warnings'])
        assert result['results'][1]['clinical'] is None
        assert result['results'][1]['recommendation']['status']=='need_review'
    finally: r.close()

@pytest.mark.parametrize('change',[{'reference_id':'unknown'},{'candidate_id':'unknown'},{'input_text':'凭空出现的文本'}])
def test_joint_output_rejects_cross_reference_insurance_and_fabricated_evidence(settings,change):
    from app.models.schemas import BatchDecisions
    item=decision('0:disease','糖尿病','disease','E11.900x001');item.update(change)
    llm=LLMService(settings.llm)
    llm.structured_once=lambda *args:BatchDecisions.model_validate({'results':[item]})
    refs=[{'reference_id':'0:disease','source_text':'糖尿病','coding_type':'disease','candidates':[{'id':'candidate-1','clinical_code':'E11.900x001','clinical_name':'糖尿病','additional_code':'','insurance_code':'E11.900'}]}]
    try:
        with pytest.raises(ServiceError): llm.decide_many('糖尿病',refs)
    finally: llm.close()
