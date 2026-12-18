import pytest
from pydantic import ValidationError
from app.models.schemas import BatchDecisionItem,CodingRequest
from app.services.mapping import resolve_candidate_mapping
from app.services.coding import CodingService
from app.core.errors import ServiceError

BASE={'reference_id':'0:disease','candidate_id':'row-a','input_text':'糖尿病','status':'recommended','reason':'原文明确','missing_information':[]}

@pytest.mark.parametrize('changes',[{'code':'E11'},{'coding_type':'disease'},{'evidence':[]},{'candidate_id':123},{'candidate_id':None},{'status':'no_match'},{'reason':'x'*161}])
def test_six_fields_reject_extra_or_invalid(changes):
    with pytest.raises(ValidationError):BatchDecisionItem.model_validate({**BASE,**changes})

def test_six_fields_required_and_nullable():
    assert set(BatchDecisionItem.model_fields)==set(BASE)
    value={**BASE,'candidate_id':None,'status':'no_match'}
    assert BatchDecisionItem.model_validate(value).candidate_id is None
    value.pop('candidate_id')
    with pytest.raises(ValidationError):BatchDecisionItem.model_validate(value)

def test_id_lookup_uses_selected_row_and_preserves_conflicts(repo):
    rows=repo.exact('disease','C00.000','test')
    for row in rows:
        selected=resolve_candidate_mapping(repo,row['id'],'disease','test')
        assert selected['candidate_id']==row['id']
        assert selected['clinical']['name']==row['clinical_name']
        assert selected['sources']==row['sources']
        assert selected['conflict'] and selected['insurance']['mapping_status']=='conflict'
    with pytest.raises(ServiceError):resolve_candidate_mapping(repo,rows[0]['id'],'procedure','test')
    with pytest.raises(ServiceError):resolve_candidate_mapping(repo,rows[0]['id'],'disease','another-version')

@pytest.mark.parametrize('original,code,additional,code_field,expected_review', [
    ('E11.900x001', 'A+', 'B*', 'clinical_code', False),
    ('E11.900x001', 'A+X*', '', 'clinical_code', False),
    ('E11.900x001', 'A', 'B', 'clinical_code', False),
    ('E11.900x001', 'B', 'B', 'additional_code', True),
    ('A00.000', 'A+', 'B*', 'clinical_code', True),
])
def test_additional_code_review_respects_mapped_primary(repo, original, code, additional, code_field, expected_review):
    row = repo.exact('disease', original, 'test')[0]
    raw_code = code if code_field == 'clinical_code' else ''
    with repo.connection() as db:
        db.execute(
            'UPDATE records SET clinical_code=?, raw_clinical_code=?, additional_code=?, code_field=? WHERE id=?',
            (code, raw_code, additional, code_field, row['id']),
        )
    selected = resolve_candidate_mapping(repo, row['id'], 'disease', 'test')
    assert selected['requires_review'] is expected_review
    assert bool(selected['review_reasons']) is expected_review
    if code_field == 'additional_code':
        assert '原始主编码为空，附加码不能自动确认为独立主编码' in selected['review_reasons']


def test_llm_failure_keeps_exact_results(settings,repo):
    class Retrieval:
        def search(self,*args):return repo.exact('disease','A00.000','test'),[],{}
    class Broken:
        def decide_many(self,*args):raise ServiceError('model_timeout','test')
    result=CodingService(settings,repo,Retrieval(),Broken()).run(CodingRequest(text='2型糖尿病；诊断为霍乱',coding_type='disease'))
    first=result['results'][0]
    assert first['match_method']=='exact_name' and first['clinical']['code']=='E11.900x001'
    assert first['candidate_id'] is not None
