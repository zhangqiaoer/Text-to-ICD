import json
import httpx
from app.services.llm import LLMService
from app.services.text import evidence_key, evidence_span


def _response(data):
    return httpx.Response(200, json={'choices': [{'message': {'content': json.dumps(data, ensure_ascii=False)}}]})


def test_evidence_key_and_span():
    text = '• 肝胆管结石伴胆管炎\n• 再燃性斑疹伤寒\\[布里尔病\\]'
    assert evidence_key('再燃性斑疹伤寒[布里尔病]') in evidence_key(text)
    assert evidence_span(text, '再燃性斑疹伤寒[布里尔病]') == '再燃性斑疹伤寒\\[布里尔病\\]'
    assert evidence_span(text, '不存在') is None


def test_decide_many_tolerates_markdown_escape_backslashes(settings):
    body = {'results': [{'reference_id': '0:disease', 'candidate_id': 'cand1',
                         'input_text': '再燃性斑疹伤寒[布里尔病]', 'status': 'recommended',
                         'reason': 'ok', 'missing_information': []}]}
    service = LLMService(settings.llm, httpx.Client(transport=httpx.MockTransport(lambda r: _response(body))))
    settings.llm.base_url = 'http://model/v1'
    settings.llm.model = 'test'
    try:
        text = '• 再燃性斑疹伤寒\\[布里尔病\\]'
        refs = [{'reference_id': '0:disease', 'query': text, 'coding_type': 'disease',
                 'candidates': [{'id': 'cand1', 'clinical_name': '再燃性斑疹伤寒\\[布里尔病\\]'}]}]
        decisions = service.decide_many(text, refs)
        assert decisions[0].status == 'recommended'
    finally:
        service.close()


def test_recommend_extracted_returns_original_text(settings, repo):
    from fastapi.testclient import TestClient
    from app.main import create_app
    from app.services.container import Services
    from app.services.llm_medical_extractor import MedicalExtraction

    service = Services(settings)

    class FakeExtractor:
        def extract(self, text, max_targets):
            return MedicalExtraction(disease=['再燃性斑疹伤寒[布里尔病]'], operation=[])

    service.medical_extractor = FakeExtractor()
    with TestClient(create_app(settings, service)) as client:
        r = client.post('/api/v1/coding/recommend-extracted',
                        headers={'X-API-Key': 'user'},
                        json={'text': '再燃性斑疹伤寒\\[布里尔病\\]', 'enable_llm': False})
        assert r.status_code == 200, r.text
        item = r.json()['results'][0]
        assert item['input_text'] == '再燃性斑疹伤寒[布里尔病]'
        assert item['original_text'] == '再燃性斑疹伤寒\\[布里尔病\\]'


def test_original_text_tracks_extracted_term_not_llm_phrase(settings, repo):
    """"我感觉感冒了" extracts "感冒": display stays the term even when the
    downstream result carries a longer evidence phrase."""
    from fastapi.testclient import TestClient
    from app.main import create_app
    from app.services.container import Services
    from app.services.llm_medical_extractor import MedicalExtraction

    service = Services(settings)

    class FakeExtractor:
        def extract(self, text, max_targets):
            return MedicalExtraction(disease=['感冒'], operation=[])

    class FakeCoding:
        def run(self, body, rid, targets_override=None):
            return {'request_id': rid, 'status': 'success', 'data_version': 'test',
                    'processing_time_ms': 0, 'warnings': [],
                    'results': [{'candidate_id': None, 'input_text': '我感觉感冒了',
                                 'coding_type': 'disease', 'source_version': 'test',
                                 'retrieval_reference_id': '0:disease', 'match_method': 'retrieval',
                                 'retrieval_queries': ['感冒'], 'clinical': None,
                                 'insurance': {'code': None, 'name': None, 'mapping_status': 'not_selected'},
                                 'recommendation': {'rank': 1, 'code': None, 'candidate_id': None,
                                                    'status': 'need_review', 'reason': 'x',
                                                    'evidence': [], 'missing_information': []},
                                 'sources': [], 'variants': [], 'warnings': []}]}

    service.medical_extractor = FakeExtractor()
    service.coding = FakeCoding()
    with TestClient(create_app(settings, service)) as client:
        r = client.post('/api/v1/coding/recommend-extracted',
                        headers={'X-API-Key': 'user'},
                        json={'text': '我感觉感冒了', 'enable_llm': False})
        assert r.status_code == 200, r.text
        item = r.json()['results'][0]
        assert item['original_text'] == '感冒'


def test_original_text_keeps_raw_escape_span(settings, repo):
    """Bracket-escaped input displays the raw span of the extracted term."""
    from fastapi.testclient import TestClient
    from app.main import create_app
    from app.services.container import Services
    from app.services.llm_medical_extractor import MedicalExtraction

    service = Services(settings)

    class FakeExtractor:
        def extract(self, text, max_targets):
            return MedicalExtraction(disease=['再燃性斑疹伤寒[布里尔病]'], operation=[])

    service.medical_extractor = FakeExtractor()
    with TestClient(create_app(settings, service)) as client:
        r = client.post('/api/v1/coding/recommend-extracted',
                        headers={'X-API-Key': 'user'},
                        json={'text': '再燃性斑疹伤寒\\[布里尔病\\]', 'enable_llm': False})
        assert r.status_code == 200, r.text
        item = r.json()['results'][0]
        assert item['original_text'] == '再燃性斑疹伤寒\\[布里尔病\\]'


def test_recommend_extracted_codes_unverified_terms(settings, repo):
    from fastapi.testclient import TestClient
    from app.main import create_app
    from app.services.container import Services
    from app.services.llm_medical_extractor import MedicalExtraction

    service = Services(settings)
    extraction = MedicalExtraction(disease=['肺结核', '细菌学检查'], operation=[])
    extraction._unverified = ['细菌学检查']

    class FakeExtractor:
        def extract(self, text, max_targets):
            return extraction

    service.medical_extractor = FakeExtractor()
    with TestClient(create_app(settings, service)) as client:
        r = client.post('/api/v1/coding/recommend-extracted',
                        headers={'X-API-Key': 'user'},
                        json={'text': '肺结核，细菌学和组织学检查都没做', 'enable_llm': False})
        assert r.status_code == 200, r.text
        d = r.json()
        assert any(w['code'] == 'extraction_term_unverified' for w in d['warnings'])
        assert d['extraction']['unverified'] == ['细菌学检查']
        assert len(d['results']) == 2
