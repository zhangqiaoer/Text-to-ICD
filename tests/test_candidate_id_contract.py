import json
import httpx
import pytest
from app.core.errors import ServiceError
from app.models.schemas import CodingRequest
from app.services.coding import CodingService
from app.services.fusion import rrf
from app.services.llm import LLMService
from app.services.retrieval import RetrievalService
from tests.test_retrieval import Reranker

class EmptyVector:
    def search(self,*args): return []

def test_same_code_variants_reach_llm_and_conflict_is_reviewed(settings,repo):
    settings.llm.base_url='http://model/v1'; settings.llm.model='test'
    rows=repo.exact('disease','C00.000','test')
    assert len(rows)==2 and rows[0]['id'] != rows[1]['id']
    fused=rrf({'keyword':rows,'vector':rows})
    assert {x['id'] for x in fused} == {x['id'] for x in rows}
    def handler(request):
        payload=json.loads(json.loads(request.content)['messages'][1]['content'])
        ref=next(r for r in payload['references'] if r['coding_type']=='disease')
        candidates=[c for c in ref['candidates'] if c['clinical_name']=='唇癌']
        assert {c['candidate_id'] for c in candidates} == {'1', '2'}
        assert all('insurance' not in str(c) for c in candidates)
        result={'results':[{'reference_id':ref['reference_id'],'candidate_id':candidates[0]['candidate_id'],
            'input_text':'唇癌','status':'recommended',
            'reason':'原文明确','missing_information':[]}]}
        return httpx.Response(200,json={'choices':[{'message':{'content':json.dumps(result)}}]})
    llm=LLMService(settings.llm,httpx.Client(transport=httpx.MockTransport(handler)))
    retrieval=RetrievalService(settings,repo,EmptyVector(),Reranker())
    try:
        result=CodingService(settings,repo,retrieval,llm).run(CodingRequest(text='唇癌',coding_type='disease'))
        item=result['results'][0]
        assert item['candidate_id'] in {r['id'] for r in rows}
        assert item['recommendation']['candidate_id']==item['candidate_id']
        assert item['recommendation']['status']=='need_review'
        assert item['clinical']['code']=='C00.000' and len(item['variants'])==2
        assert item['insurance']['mapping_status']=='conflict'
    finally: retrieval.close();llm.close()

@pytest.mark.parametrize('candidate_id,code', [('missing','A'), ('2','A')])
def test_reject_unknown_or_cross_group_candidate_id(settings,candidate_id,code):
    settings.llm.base_url='http://model/v1';settings.llm.model='test'
    refs=[{'reference_id':'0:disease','source_text':'甲','coding_type':'disease','candidates':[
        {'id':'id-a','clinical_code':'A','clinical_name':'甲','additional_code':''}]},
        {'reference_id':'1:disease','source_text':'乙','coding_type':'disease','candidates':[
        {'id':'id-b','clinical_code':'B','clinical_name':'乙','additional_code':''}]}]
    def handler(request):
        result={'results':[{'reference_id':'0:disease','candidate_id':candidate_id,'input_text':'甲',
            'status':'recommended','reason':'测试',
            'missing_information':[]}]}
        return httpx.Response(200,json={'choices':[{'message':{'content':json.dumps(result)}}]})
    llm=LLMService(settings.llm,httpx.Client(transport=httpx.MockTransport(handler)))
    try:
        with pytest.raises(ServiceError,match='候选ID'):
            llm.decide_many('甲；乙',refs)
    finally: llm.close()

def test_reject_candidate_id_code_mismatch(settings):
    from app.models.schemas import BatchDecisions
    llm=LLMService(settings.llm)
    refs=[{'reference_id':'0:disease','source_text':'甲','coding_type':'disease','candidates':[
        {'id':'id-a','clinical_code':'A','clinical_name':'甲','additional_code':''},
        {'id':'id-b','clinical_code':'B','clinical_name':'甲','additional_code':''}]}]
    llm.structured_once=lambda *a: BatchDecisions.model_validate({'results':[{'reference_id':'0:disease',
        'candidate_id':'1','input_text':'甲','code':'B','status':'recommended',
        'reason':'测试','missing_information':[]}]})
    try:
        from pydantic import ValidationError
        with pytest.raises(ValidationError): llm.decide_many('甲',refs)
    finally:llm.close()


@pytest.mark.parametrize('case', ['valid', 'invalid_schema', 'wrong_candidate'])
def test_root_array_preserves_schema_and_candidate_checks(settings, case):
    settings.llm.base_url='http://model/v1'
    settings.llm.model='test'
    reference={'reference_id':'0:disease','source_text':'甲','coding_type':'disease',
               'candidates':[{'id':'id-a','clinical_name':'甲'}]}
    item={'reference_id':'0:disease','candidate_id':'1','input_text':'甲',
          'status':'recommended','reason':'匹配','missing_information':[]}
    if case == 'invalid_schema':
        item['status']='not_a_status'
    if case == 'wrong_candidate':
        item['candidate_id']='other-id'
    def handler(request):
        return httpx.Response(200,json={'choices':[{'message':{'content':json.dumps([item])}}]})
    llm=LLMService(settings.llm,httpx.Client(transport=httpx.MockTransport(handler)))
    try:
        if case == 'valid':
            assert llm.decide_many('甲',[reference])[0].candidate_id=='id-a'
        else:
            with pytest.raises(ServiceError) as exc:
                llm.decide_many('甲',[reference])
            assert exc.value.code == ('invalid_llm_json' if case == 'invalid_schema' else 'llm_outside_candidates')
    finally:
        llm.close()


@pytest.mark.parametrize('chosen', ['shared', 'other', 'unknown'])
def test_inline_candidates_reuse_short_ids_and_enforce_group_membership(settings, chosen):
    settings.llm.base_url = 'http://model/v1'
    settings.llm.model = 'test'
    shared = {'id': 'shared', 'clinical_name': '共享候选', 'insurance_code': 'hidden'}
    refs = [
        {'reference_id': '0:disease', 'source_text': '甲', 'coding_type': 'disease',
         'candidates': [shared]},
        {'reference_id': '1:disease', 'source_text': '乙', 'coding_type': 'disease',
         'candidates': [shared, {'id': 'other', 'clinical_name': '另一候选'}]},
    ]
    calls = []

    def handler(request):
        messages = json.loads(request.content)['messages']
        payload = json.loads(messages[1]['content'])
        calls.append(payload)
        assert 'candidate_catalog' not in payload
        assert [r['candidates'] for r in payload['references']] == [
            [{'candidate_id': '1', 'clinical_name': '共享候选'}],
            [{'candidate_id': '1', 'clinical_name': '共享候选'},
             {'candidate_id': '2', 'clinical_name': '另一候选'}],
        ]
        assert all(set(r) == {'reference_id', 'source_text', 'coding_type', 'candidates'}
                   for r in payload['references'])
        assert '当前组 candidates' in messages[0]['content']
        assert all(field not in messages[0]['content']
                   for field in ('旧接口', 'target_text', 'retrieval_queries', 'search_term', 'candidate_catalog'))
        item = {'reference_id': '0:disease', 'candidate_id': {'shared': '1', 'other': '2', 'unknown': '99'}[chosen], 'input_text': '甲',
                'status': 'recommended', 'reason': '匹配', 'missing_information': []}
        return httpx.Response(200, json={'choices': [{'message': {'content': json.dumps({'results': [item]})}}]})

    llm = LLMService(settings.llm, httpx.Client(transport=httpx.MockTransport(handler)))
    try:
        if chosen == 'shared':
            assert llm.decide_many('甲；乙', refs)[0].candidate_id == chosen
        else:
            with pytest.raises(ServiceError) as exc:
                llm.decide_many('甲；乙', refs)
            assert exc.value.code == 'llm_outside_candidates'
        assert len(calls) == 1
    finally:
        llm.close()


def test_parse_batch_keeps_valid_rows_when_one_row_violates_schema():
    from app.models.schemas import BatchDecisions
    from app.services.llm import parse_json

    valid = {'reference_id': '0:disease', 'candidate_id': '1', 'input_text': '甲',
             'status': 'recommended', 'reason': '原文匹配', 'missing_information': []}
    invalid = dict(valid, reference_id='1:disease', status='unknown')
    parsed = parse_json(json.dumps({'results': [invalid, valid]}), BatchDecisions)
    assert [item.reference_id for item in parsed.results] == ['0:disease']
