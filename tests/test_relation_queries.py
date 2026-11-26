import pytest
from app.services.text import relation_queries
from app.services.coding import CodingService
from app.models.schemas import CodingRequest,BatchDecisionItem

@pytest.mark.parametrize('text,expected',[
 ('2型糖尿病合并高血压病',['2型糖尿病合并高血压病','2型糖尿病','高血压病']),
 ('糖尿病并发肺炎',['糖尿病并发肺炎','糖尿病','肺炎']),
 ('肾性贫血继发于慢性肾脏病',['肾性贫血继发于慢性肾脏病','肾性贫血','慢性肾脏病']),
 ('糖尿病不伴肾病',['糖尿病不伴肾病']),
 ('肺炎（伴胸痛）',['肺炎（伴胸痛）']),
 ('由于长期吸烟导致肺癌',['由于长期吸烟导致肺癌']),
])
def test_relation_queries_preserve_whole(text,expected):assert relation_queries(text)==expected

@pytest.mark.parametrize('enable_llm',[True,False])
def test_components_are_grouped_retrieval_views(settings,repo,enable_llm):
 text='2型糖尿病合并霍乱'
 class Retrieval:
  def __init__(self):
   from types import SimpleNamespace
   self.calls=[]
   self.cache={('disease','test'):SimpleNamespace(names={'霍乱':[],'2型糖尿病':[]})}
  def search(self,q,*a):
   self.calls.append(q)
   return repo.exact('disease','A00.000' if q=='霍乱' else 'E11.900x001','test'),[],{}
 class LLM:
  def decide_many(self,original,refs):
   assert len(refs)==1 and refs[0]['query']==text
   assert refs[0]['retrieval_queries']==[text,'2型糖尿病','霍乱']
   assert len(refs[0]['candidates'])==2
   return [BatchDecisionItem(reference_id=refs[0]['reference_id'],candidate_id=None,input_text=text,status='need_review',reason='组合关系需审核',missing_information=[])]
 retrieval=Retrieval()
 out=CodingService(settings,repo,retrieval,LLM()).run(CodingRequest(text=text,coding_type='disease',enable_llm=enable_llm))
 assert retrieval.calls==[text,'2型糖尿病','霍乱']
 assert len(out['results'])==1
 assert len(out['results'][0]['candidates'])==2
 assert out['results'][0]['recommendation']['status']=='need_review'
