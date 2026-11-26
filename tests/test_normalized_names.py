from app.services.text import normalize,split_targets
from app.services.retrieval import RetrievalService
from app.services.coding import CodingService
from app.models.schemas import CodingRequest
from tests.test_retrieval import Reranker

class NeverVectors:
 def search(self,*a):raise AssertionError('unique normalized hit must not retrieve')
class NeverLLM:
 def decide_many(self,*a):raise AssertionError('unique normalized hit must not call LLM')

def test_normalized_names_and_codes_use_cache(settings,repo,monkeypatch):
 with repo.connection() as db:
  db.execute("UPDATE records SET clinical_name='高血压病Ⅲ级（极高危）',clinical_code='Ｉ１０.ｘ０９' WHERE clinical_code='A00.000'")
 r=RetrievalService(settings,repo,NeverVectors(),Reranker())
 try:
  assert normalize('高血压病Ⅲ级（极高危）') in r.cache[('disease','test')].names
  monkeypatch.setattr(repo,'all',lambda *a:(_ for _ in ()).throw(AssertionError('must use cached index')))
  for text in ('高血压病III级(极高危)','I10.x09'):
   result=CodingService(settings,repo,r,NeverLLM()).run(CodingRequest(text=text,coding_type='disease'))['results'][0]
   assert result['candidate_id'] and result['clinical']['code']=='Ｉ１０.ｘ０９'
   assert result['match_method'].startswith('exact_')
 finally:r.close()

def test_normalization_collision_preserves_both_records(settings,repo):
 with repo.connection() as db:
  db.execute("UPDATE records SET clinical_name='Ａ病' WHERE clinical_code='A00.000'")
  db.execute("UPDATE records SET clinical_name='A病' WHERE clinical_code='E11.900x001'")
 r=RetrievalService(settings,repo,NeverVectors(),Reranker())
 try:assert len(r.exact_target('A病','disease','test'))==2
 finally:r.close()

def test_shared_negation_split_keeps_scope():
 targets=split_targets(normalize('否认糖尿病，高血压'),'auto')
 assert [t.text for t in targets]==['否认糖尿病','高血压']
 assert all(t.scope_text=='否认糖尿病,高血压' for t in targets)
