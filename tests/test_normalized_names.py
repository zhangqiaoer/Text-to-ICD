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


def test_numeric_name_variants_are_contextual(settings, repo):
    from app.services.text import numeric_name_key
    from app.services.container import Services

    for spelling in ('2', '２', '二', '两', 'Ⅱ', 'II', '贰'):
        assert numeric_name_key(spelling + '型糖尿病') == '2型糖尿病'
    for text in ('十二指肠', 'J0-1综合征', 'DS分期C期', '1-2级', '1.2级'):
        assert numeric_name_key(text) == text
    service = Services(settings)
    try:
        rows = service.retrieval.exact_target('Ⅱ型糖尿病', 'disease', 'test')
        assert [row['clinical_code'] for row in rows] == ['E11.900x001']
    finally:
        service.close()


def test_numeric_expansion_debug_and_original_text(settings, repo):
    from app.models.schemas import CodingRequest
    from app.services.container import Services

    services = Services(settings)
    try:
        response = services.coding.run(
            CodingRequest(text='Ⅱ 型糖尿病', debug=True)
        )
        assert response['results'][0]['source_text'] == 'Ⅱ 型糖尿病'
        assert response['results'][0]['clinical']['code'] == 'E11.900x001'
        assert 'llm_ms' not in response['timings']
        disease_queries = [entry for entry in response['numeric_exact_queries']
                           if entry['coding_type'] == 'disease']
        assert {'2型糖尿病', '二型糖尿病', 'Ⅱ型糖尿病', 'II型糖尿病'} <= set(disease_queries[0]['variants'])
    finally:
        services.close()



def test_keyword_search_normalizes_number_in_colloquial_query(settings, repo):
    retrieval = RetrievalService(settings, repo, NeverVectors(), Reranker())
    try:
        query = '我想查一下Ⅱ 型糖尿病怎么编码'
        assert '2型' in retrieval.tokenize(query)
        assert retrieval.tokenize(query) == retrieval.tokenize(query.replace('Ⅱ', '二'))
        assert retrieval.keyword(query, 'disease', 'test', 5)[0]['clinical_name'] == '2型糖尿病'
    finally:
        retrieval.close()
