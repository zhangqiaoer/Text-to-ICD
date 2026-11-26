from app.services.fusion import rrf
from app.services.retrieval import RetrievalService
from app.services.coding import CodingService
from app.services.text import split_targets
from app.models.schemas import CodingRequest,Decision
from app.core.errors import ServiceError

class Vectors:
    def search(self,*args): raise ServiceError('index_missing','test')

class Reranker:
    def rank(self,query,candidates): return candidates

class LLM:
    def decide_many(self,*args): raise ServiceError('model_not_configured','test')

def test_rrf_dedup_versions_and_scores():
    a={'id':'a','coding_type':'disease','source_version':'a','clinical_code':'1','keyword_score':4}
    b={**a,'id':'b','source_version':'b'}
    result=rrf({'keyword':[a,a,b],'vector':[{**a,'vector_score':.8}]})
    assert len(result)==2
    assert result[0]['sources']==['keyword','vector']
    assert result[0]['keyword_score']==4 and result[0]['vector_score']==.8

def test_keyword_exact_and_bm25(settings,repo):
    r=RetrievalService(settings,repo,Vectors(),Reranker())
    assert not r.keyword('E11.900x001','disease','test',5)
    assert r.exact_target('E11.900x001','disease','test')
    assert r.keyword('2型糖尿病','disease','test',5)[0]['clinical_name']=='2型糖尿病'
    assert r.keyword('腹腔镜胆囊','procedure','test',5)[0]['clinical_code']=='00.0100x001'

def test_multiple_types_and_qualifiers():
    targets=split_targets('疑似糖尿病；腹腔镜胆囊切除术','auto')
    assert [x.coding_type for x in targets]==['disease','procedure']
    assert targets[0].text=='疑似糖尿病'

def test_no_llm_never_confirmed_and_no_fake_mapping(settings,repo):
    retrieval=RetrievalService(settings,repo,Vectors(),Reranker())
    s=CodingService(settings,repo,retrieval,LLM())
    result=s.run(CodingRequest(text='诊断为2型糖尿病；已行腹腔镜胆囊切除术',enable_llm=False))
    assert len(result['results'])==2
    assert all(r['recommendation']['status']=='need_review' for r in result['results'])
    assert all(r['insurance']['mapping_status']=='not_selected' for r in result['results'])
    assert result['status']=='degraded'

def test_original_context_does_not_block_recommendation(settings,repo):
    from app.models.schemas import BatchDecisionItem
    class GoodVectors:
        def search(self,*args): return []
    class BadExtraction:
        def decide_many(self,*args): return [BatchDecisionItem(candidate_id=repo.exact('disease','E11.900x001','test')[0]['id'],reference_id='0:disease',input_text='2型糖尿病',status='recommended',reason='test',missing_information=[])]
    s=CodingService(settings,repo,RetrievalService(settings,repo,GoodVectors(),Reranker()),BadExtraction())
    result=s.run(CodingRequest(text='否认2型糖尿病',enable_llm=True))
    r=result['results'][0]
    assert r['recommendation']['status']=='recommended'
    assert r['insurance']['code']=='E11.900'


def test_no_llm_no_rerank_selects_first_ranked_and_resolves_mapping(settings,repo):
    row=repo.exact('disease','E11.900x001','test')[0]
    class StubRetrieval:
        cache={}
        def exact_target(self,*args): return []
        def search(self,*args): return [dict(row,final_rank=1)],[],{}
    service=CodingService(settings,repo,StubRetrieval(),LLM())
    result=service.run(CodingRequest(text='糖尿病相关疾病',coding_type='disease',
                                     enable_llm=False,enable_rerank=False))
    item=result['results'][0]
    assert item['candidate_id']==row['id']
    assert item['clinical']['code']=='E11.900x001'
    assert item['insurance']['mapping_status']=='mapped'
    assert item['insurance']['code']=='E11.900'
    assert item['recommendation']['status']=='need_review'
    assert '首位候选' in item['recommendation']['reason']

def test_no_llm_no_rerank_preserves_missing_insurance_status(settings,repo,monkeypatch):
    row=repo.exact('disease','E11.900x001','test')[0]
    class StubRetrieval:
        cache={}
        def exact_target(self,*args): return []
        def search(self,*args): return [dict(row,final_rank=1)],[],{}
    from app.services import coding
    monkeypatch.setattr(coding,'resolve_candidate_mapping',lambda *args:{
        'clinical':{'code':row['clinical_code'],'name':row['clinical_name']},
        'insurance':{'code':None,'name':None,'mapping_status':'missing'},'sources':[],
        'conflict':False,'requires_review':False})
    service=CodingService(settings,repo,StubRetrieval(),LLM())
    item=service.run(CodingRequest(text='糖尿病相关疾病',coding_type='disease',
                     enable_llm=False,enable_rerank=False))['results'][0]
    assert item['clinical']['code']=='E11.900x001'
    assert item['insurance']['code'] is None
    assert item['insurance']['mapping_status']=='missing'
    assert item['recommendation']['status']=='need_review'
