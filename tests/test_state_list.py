import pytest
from app.services.text import normalize,split_targets
from app.models.schemas import CodingRequest
from app.services.coding import CodingService

TEXT='否认糖尿病，考虑冠心病，既往高血压病史，拟行冠状动脉造影'
EXPECTED=['否认糖尿病','考虑冠心病','既往高血压病史','拟行冠状动脉造影']

def test_independent_status_scopes():
    targets=split_targets(normalize(TEXT),'auto')
    assert [t.text for t in targets]==EXPECTED
    assert [t.coding_type for t in targets]==['disease','disease','disease','procedure']
    assert [t.text for t in split_targets(normalize('否认糖尿病，高血压'),'auto')]==['否认糖尿病','高血压']

@pytest.mark.parametrize('enable_llm',[False,True])
def test_each_status_item_retrieved_with_or_without_llm(settings,repo,enable_llm):
    class Retrieval:
        def __init__(self):self.calls=[]
        def search(self,text,kind,*args):self.calls.append((text,kind));return [],[],{}
    class Never:
        def decide_many(self,*args):raise AssertionError('no candidates')
    retrieval=Retrieval()
    response=CodingService(settings,repo,retrieval,Never()).run(CodingRequest(text=TEXT,enable_llm=enable_llm))
    assert {q for q,k in retrieval.calls}==set(EXPECTED)
    assert len(retrieval.calls)==(8 if enable_llm else 4)
    assert [r['input_text'] for r in response['results']]==EXPECTED
