from app.models.schemas import CodingRequest
from app.services.coding import CodingService

class Never:
    def search(self,*args):raise AssertionError('exact match called retrieval')
    def decide_many(self,*args):raise AssertionError('exact match called LLM')

def test_unique_exact_name_and_code_skip_models(settings,repo):
    for text,method in [('  2型糖尿病  ','exact_name'),('E11.900x001','exact_code')]:
        r=CodingService(settings,repo,Never(),Never()).run(CodingRequest(text=text,coding_type='auto'))['results'][0]
        assert r['match_method']==method
        assert r['candidate_id']==repo.exact('disease','E11.900x001','test')[0]['id']
        assert r['clinical']['code']=='E11.900x001' and r['insurance']['code']=='E11.900'
        assert r['recommendation']['status']=='recommended'

def test_exact_hit_still_checks_missing_mapping(settings,repo):
    r=CodingService(settings,repo,Never(),Never()).run(CodingRequest(text='霍乱'))['results'][0]
    assert r['match_method']=='exact_name' and r['recommendation']['status']=='need_review'
    assert r['insurance']['mapping_status']=='missing'

def test_ambiguous_code_uses_retrieval(settings,repo):
    class Retrieval:
        def __init__(self):self.calls=[]
        def search(self,*args):self.calls.append(args);return [],[],{}
    retrieval=Retrieval()
    r=CodingService(settings,repo,retrieval,Never()).run(CodingRequest(text='C00.000',coding_type='disease',enable_llm=False))
    assert retrieval.calls and r['results'][0]['match_method']=='retrieval'
