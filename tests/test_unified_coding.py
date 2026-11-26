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
                    assert ref['candidates'][0]['retrieval_origins'] == ['target', 'whole_text']
                if ref['coding_type'] == 'disease' or len(expected) > 1:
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
        result = client.post(f'/api/v1/coding/{route}', headers={'X-API-Key': 'user'},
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
    assert response['results'][0]['source_text'] == query.split('；')[0].rstrip('。')
    if len(expected) > 1:
        assert response['results'][1]['input_text'] == '胆囊相关手术'
