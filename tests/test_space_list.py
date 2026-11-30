from app.services.text import split_targets
from app.models.schemas import CodingRequest,BatchDecisionItem
from app.services.coding import CodingService


def test_medical_space_list_and_preserve_prose():
    assert [t.text for t in split_targets('2型糖尿病 肠胃炎','disease')]==['2型糖尿病','肠胃炎']
    assert [t.text for t in split_targets('2型 糖尿病','disease')]==['2型 糖尿病']
    assert [t.text for t in split_targets('否认 糖尿病','disease')]==['否认 糖尿病']


def test_exact_plus_unmatched_item_keeps_own_candidates(settings,repo):
    class Retrieval:
        def __init__(self):self.calls=[]
        def search(self,text,*args):
            self.calls.append(text)
            return repo.exact('disease','A00.000','test'),[],{}
    class LLM:
        def decide_many(self,text,refs):
            assert len(refs)==1 and refs[0]['query']=='肠胃炎'
            return [BatchDecisionItem(reference_id=refs[0]['reference_id'],candidate_id=None,input_text='肠胃炎',status='no_match',reason='没有足够匹配',missing_information=[])]
    retrieval=Retrieval()
    out=CodingService(settings,repo,retrieval,LLM()).run(CodingRequest(text='2型糖尿病 肠胃炎',coding_type='disease'))
    assert retrieval.calls==['2型糖尿病 肠胃炎', '肠胃炎']
    assert len(out['results'])==2
    first,second=out['results']
    assert first['clinical']['code']=='E11.900x001' and first['match_method']=='exact_name'
    assert second['input_text']=='肠胃炎' and second['recommendation']['status']=='no_match'
    assert second['candidate_id'] is None and second['candidates'][0]['clinical_code']=='A00.000'
