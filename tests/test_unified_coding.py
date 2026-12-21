import pytest

from app.models.schemas import BatchDecisionItem, CodingRequest
from fastapi.testclient import TestClient
from app.main import create_app
from app.services.container import Services
from app.services.text import normalize


@pytest.mark.parametrize('route', ['recommend', 'recommend-extracted'])
@pytest.mark.parametrize('query,expected', [
    ('2型糖尿病。', ['E11.900x001']),
    ('２型糖尿病；胆囊相关手术', ['E11.900x001', '00.0100x001']),
])
def test_unified_recall_and_selection(settings, repo, query, expected, route, monkeypatch):
    disease = repo.exact('disease', 'E11.900x001', 'test')[0]
    procedure = repo.exact('procedure', '00.0100x001', 'test')[0]
    calls = []
    selections = []

    class Retrieval:
        cache = {}

        def exact_target(self, text, kind, version):
            calls.append(('exact', text, kind))
            if text == '2型糖尿病' and kind == 'disease':
                return [disease]
            return []

        def search(self, text, kind, version, rerank):
            calls.append(('search', text, kind))
            if kind == 'procedure':
                return [procedure, procedure], [], {}
            return [disease], [], {}

    class LLM:
        def decide_many(self, text, references):
            assert text == query
            for ref in references:
                ids = [row['id'] for row in ref['candidates']]
                assert len(ids) == len(set(ids))
                assert disease['id'] not in ids
                assert ref['retrieval_query'] != '2型糖尿病'
                if ref['coding_type'] == 'procedure' and ref['retrieval_query'] != '2型糖尿病':
                    assert ref['candidates'][0]['retrieval_origins'] == ['target']
                if ids:
                    selections.append(BatchDecisionItem(
                        reference_id=ref['reference_id'], candidate_id=ids[0],
                        input_text='胆囊', status='recommended',
                        reason='选择候选', missing_information=[]))
            return selections

    services = Services(settings)
    def reject_extraction(*args, **kwargs):
        pytest.fail('Recommendation invoked the term extractor')
    monkeypatch.setattr(services.medical_extractor, 'extract', reject_extraction)
    with TestClient(create_app(settings, services)) as client:
        monkeypatch.setattr(services.coding, 'retrieval', Retrieval())
        monkeypatch.setattr(services.coding, 'llm', LLM())
        result = client.post(f'/icdcoding/{route}', headers={'X-API-Key': 'user'},
                             json=CodingRequest(text=query).model_dump())
    assert result.status_code == 200, result.text
    response = result.json()
    if len(expected) == 1:
        assert not any(call[0] == 'search' for call in calls)
        assert not selections
    else:
        assert ('search', normalize(query), 'disease') in calls
        assert ('search', normalize(query), 'procedure') in calls
        assert len(selections) == len(expected) - 1
        assert not any(call[:2] == ('search', '2型糖尿病') for call in calls)
    assert ('exact', normalize(query).rstrip('。'), 'disease') in calls
    assert [r['clinical']['code'] for r in response['results']] == expected
    assert response['results'][0]['source_texts'][0] == query.split('；')[0].rstrip('。')
    if len(expected) > 1:
        assert response['results'][1]['source_texts'][0] == '胆囊相关手术'


def test_unified_caps_fragments_and_limits_whole_candidates_only_for_llm(settings, repo):
    from app.services.coding import CodingService

    settings.retrieval.update(medical_text_min_vector_score=0.65, rerank_top_k=30)
    text = '疑似贫血；急性胃炎；慢性头痛；持续咳嗽'
    whole_calls = []

    def row(cid, score=None):
        return {'id': cid, 'clinical_name': cid, 'vector_score': score}

    class Retrieval:
        def exact_target(self, *args):
            return []

        def search(self, query, *args):
            if query == normalize(text):
                whole_calls.append(query)
                return [row('shared', .80), row('both', .85), row('shared', .82), row('whole-low', .64),
                        *[row(f'whole-{i}', .70) for i in range(60)]], [], {}
            return [row('shared', .64), row('both', .90), row('local-keyword'), row('local-keyword'),
                    row('local-low', .64), *[row(f'{query}-local-{i}', .65) for i in range(60)]], [], {}

    class LLM:
        def decide_many(self, _, references):
            assert len(references) == 4
            for ref in references:
                rows = ref['candidates']
                assert len(rows) == len({r['id'] for r in rows}) == 30
                assert [r['final_rank'] for r in rows] == list(range(1, 31))
                by_id = {r['id']: r for r in rows}
                assert 'shared' not in by_id
                assert len(ref['whole_candidates']) == 40
                whole = {row['id']: row for row in ref['whole_candidates']}
                assert whole['shared']['vector_score'] == .80
                assert whole['shared']['retrieval_origins'] == ['whole_text']
                assert not {'both', 'whole-low'} & whole.keys()
                assert not (by_id.keys() & whole.keys())
                assert by_id['both']['retrieval_origins'] == ['target']
                assert by_id['local-keyword']['retrieval_origins'] == ['target']
                assert f"{ref['retrieval_query']}-local-0" in by_id  # Threshold is inclusive.
                assert not {'local-low', 'whole-low'} & by_id.keys()
            return []

    result = CodingService(settings, repo, Retrieval(), LLM()).run(
        CodingRequest(text=text, coding_type='disease', return_candidates=False, debug=True))
    assert len(result['results']) == 4
    assert result['candidate_pool_count'] == 175
    assert result['llm_whole_candidate_count'] == 40
    assert whole_calls == [normalize(text)]
    assert not any(w['code'] == 'low_vector_similarity' for w in result['warnings'])



def test_local_candidate_limit_is_shared_across_types():
    from app.services.coding import _allocate_candidates

    groups = {}
    for kind in ('disease', 'procedure'):
        groups[f'0:{kind}'] = {
            'query_index': 0, 'coding_type': kind,
            'candidates': [{'id': f'{kind}-{i}', 'retrieval_origins': ['target']} for i in range(30)],
        }
    whole = {'disease': [{'id': 'whole-disease'}], 'procedure': [{'id': 'whole-procedure'}]}
    count, whole_pool = _allocate_candidates(groups, whole, set(), 30)
    assert count == 32
    assert [row['id'] for row in whole_pool] == ['whole-disease', 'whole-procedure']
    for group in groups.values():
        rows = group['candidates']
        assert sum('target' in r['retrieval_origins'] for r in rows) == 15
        assert [r['id'] for r in rows if 'whole_text' in r['retrieval_origins']] == []


@pytest.mark.parametrize('selection,evidence,warning', [
    ('whole', '胆囊', None),
    ('whole', '胆囊相关手术；贫血', 'invalid_extraction_evidence'),
    ('other_local', '胆囊', 'llm_outside_candidates'),
    ('wrong_type', '胆囊', 'llm_outside_candidates'),
])
def test_whole_candidates_are_only_selectable_within_type_and_source(settings, repo, selection, evidence, warning):
    from app.services.coding import CodingService

    whole = repo.exact('procedure', '00.0100x001', 'test')[0]
    wrong_type = repo.exact('disease', 'E11.900x001', 'test')[0]
    other_local = dict(whole, id='other-local')
    text = '胆囊相关手术；贫血相关检查'
    selected = {'whole': whole, 'wrong_type': wrong_type, 'other_local': other_local}[selection]

    class Retrieval:
        def exact_target(self, *args):
            return []

        def search(self, query, kind, *_):
            if query == normalize(text):
                return [whole if kind == 'procedure' else wrong_type], [], {}
            if query == '贫血相关检查' and kind == 'procedure':
                return [other_local], [], {}
            return [], [], {}

    class LLM:
        def decide_many(self, _, references):
            ref = next(r for r in references if r['reference_id'] == '0:procedure')
            assert ref['candidates'] == []
            assert [row['id'] for row in ref['whole_candidates']] == [whole['id']]
            return [BatchDecisionItem(reference_id=ref['reference_id'],
                                      candidate_id=selected['id'], input_text=evidence,
                                      status='recommended', reason='匹配', missing_information=[])]

    result = CodingService(settings, repo, Retrieval(), LLM()).run(
        CodingRequest(text=text, return_candidates=False, debug=True))
    assert result['candidate_pool_count'] == 3
    assert result['llm_whole_candidate_count'] == 2
    assert {row['id'] for row in result['whole_text_candidates']} == {whole['id'], wrong_type['id']}
    first = result['results'][0]
    if warning:
        assert warning in {item['code'] for item in result['warnings']}
        assert first['clinical'] is None
    else:
        assert first['source_text'] == '胆囊相关手术'
        assert first['clinical']['code'] == whole['clinical_code']
        assert first['selection_source'] == 'whole_text'


def test_cross_segment_evidence_merges_diagnosis_and_drops_only_invalid_row(settings, repo):
    from app.services.coding import CodingService

    disease = repo.exact('disease', 'E11.900x001', 'test')[0]
    first, second = '患者接受治疗', '明确诊断为2型糖尿病'
    text = f'{first}；{second}'

    class Retrieval:
        def exact_target(self, *args):
            return []

        def search(self, *args):
            return [disease], [], {}

    class LLM:
        def decide_many(self, _, references):
            return [
                BatchDecisionItem(reference_id=ref['reference_id'], candidate_id=disease['id'],
                                  input_text=quote, status='recommended', reason='有原文依据',
                                  missing_information=[])
                for ref, quote in ((references[0], second), (references[0], text),
                                   (references[1], second))
            ]

    result = CodingService(settings, repo, Retrieval(), LLM()).run(
        CodingRequest(text=text, coding_type='disease'))
    assert len(result['results']) == 1
    diagnosis = result['results'][0]
    assert diagnosis['candidate_id'] == disease['id']
    assert diagnosis['source_texts'] == [first, second]
    assert diagnosis['recommendation']['evidence'] == [second]
    assert diagnosis['recommendation']['status'] == 'recommended'
    assert [warning['code'] for warning in result['warnings']] == ['invalid_extraction_evidence']
