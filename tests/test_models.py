import json
import httpx
import pytest
from app.services.embedding import EmbeddingService
from app.services.reranker import RerankerService
from app.services.llm import LLMService,parse_json
from app.models.schemas import Decision,BatchDecisions,BatchDecisionItem
from app.core.errors import ServiceError

def client(handler): return httpx.Client(transport=httpx.MockTransport(handler))

def test_embedding_sorted_and_validated(settings):
    settings.embedding.dimension=2
    service=EmbeddingService(settings.embedding,client(lambda r:httpx.Response(200,json={'data':[{'index':1,'embedding':[0,1]},{'index':0,'embedding':[1,0]}]})))
    assert service.encode(['a','b'])==[[1,0],[0,1]]

@pytest.mark.parametrize('vectors',[[[1]],[[0,0]],[[1,float('nan')]]])
def test_embedding_bad_dimension_or_value(settings,vectors):
    settings.embedding.dimension=2
    s=EmbeddingService(settings.embedding)
    s.post=lambda *args:{'data':[{'index':0,'embedding':vectors[0]}]}
    with pytest.raises(ServiceError): s.encode(['x'])

def test_timeout_retry(settings):
    attempts=[];settings.embedding.max_retries=1
    def handler(r):
        attempts.append(1);raise httpx.ReadTimeout('sensitive text')
    with pytest.raises(ServiceError,match='模型服务调用失败') as e:
        EmbeddingService(settings.embedding,client(handler)).encode(['x'])
    assert e.value.code=='model_timeout' and len(attempts)==2

def test_401_no_retry(settings):
    attempts=[]
    def handler(r): attempts.append(1);return httpx.Response(401)
    with pytest.raises(ServiceError): EmbeddingService(settings.embedding,client(handler)).encode(['x'])
    assert len(attempts)==1

def test_rerank_order_and_no_missing_indices(settings):
    s=RerankerService(settings.reranker,client(lambda r:httpx.Response(200,json={'results':[{'index':1,'relevance_score':.9},{'index':0,'relevance_score':.1}]})))
    result=s.rank('query',[{'searchable_text':'a'},{'searchable_text':'b'}])
    assert result[0]['searchable_text']=='b'
    s.post=lambda *args:{'results':[{'index':0,'relevance_score':.1}]}
    with pytest.raises(ServiceError): s.rank('query',[{'searchable_text':'a'},{'searchable_text':'b'}])

def test_json_parsing():
    result=parse_json('```json\n'+json.dumps({'code':None,'status':'need_review','reason':'缺少部位','evidence':[],'missing_information':['部位']})+'\n```',Decision)
    assert result.status=='need_review'

@pytest.mark.parametrize('code,evidence,status',[('FAKE',['糖尿病'],'recommended'),('E11',['并发症'],'recommended'),('E11',[],'recommended')])
def test_llm_hallucination_rejected(settings,code,evidence,status):
    s=LLMService(settings.llm)
    s.structured_once=lambda *args:BatchDecisions(results=[BatchDecisionItem(candidate_id=('unknown' if code=='FAKE' else 'candidate-1'),reference_id='0:disease',input_text=('凭空文本' if evidence!=['糖尿病'] else '糖尿病'),status=status,reason='test',missing_information=[])])
    with pytest.raises(ServiceError): s.decide_many('糖尿病',[{'reference_id':'0:disease','query':'糖尿病','coding_type':'disease','candidates':[{'id':'candidate-1','clinical_code':'E11','clinical_name':'糖尿病','additional_code':''}]}])

def test_llm_prompt_clinical_only(settings):
    s=LLMService(settings.llm)
    def structured(system,payload,schema):
        assert 'insurance' not in str(payload) and 'secret' not in str(payload)
        return BatchDecisions(results=[BatchDecisionItem(candidate_id='candidate-1',reference_id='0:disease',input_text='糖尿病',status='recommended',reason='原文吻合',missing_information=[])])
    s.structured_once=structured
    assert s.decide_many('糖尿病',[{'reference_id':'0:disease','query':'糖尿病','coding_type':'disease','candidates':[{'id':'candidate-1','clinical_code':'E11','clinical_name':'糖尿病','additional_code':'','insurance_code':'secret','insurance':{'code':'secret'}}]}])[0].status=='recommended'
