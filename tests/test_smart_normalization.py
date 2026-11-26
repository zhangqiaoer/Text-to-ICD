import json

import httpx
import pytest
from fastapi.testclient import TestClient
from openpyxl import load_workbook

from app.main import create_app
from app.services.container import Services
from app.services.lab_result import result_name_key, result_queries, result_conflicts
from app.services.llm import LLMService
from app.services.llm_medical_extractor import MedicalTextExtractor


BASE = '结核性肺炎，痰培养'
HEADERS = {'X-API-Key': 'user'}


def mock_llm(settings, handler):
    settings.llm.base_url = 'http://model/v1'
    settings.llm.model = 'test'

    def respond(request):
        messages = json.loads(request.content)['messages']
        payload = handler(json.loads(messages[1]['content']))
        return httpx.Response(200, json={'choices': [{'message': {'content': json.dumps(payload, ensure_ascii=False)}}]})

    return LLMService(settings.llm, httpx.Client(transport=httpx.MockTransport(respond)))


def pair(source, term):
    return {'source_text': source, 'search_term': term}


def test_status_equivalence_is_limited_to_test_results():
    key = result_name_key(BASE + '阳性')
    assert result_name_key('结核性肺炎痰培养（＋）') == key
    assert result_name_key(BASE + '阴性') == result_name_key(BASE + '(-)') != key
    assert result_conflicts(BASE + '阳性', BASE + '(-)')
    assert result_conflicts(BASE + '(+)', '结核性肺炎，未做痰培养')
    assert result_conflicts('结核性肺炎，未做痰培养', BASE + '阳性')
    assert result_conflicts(BASE + '阳性', '结核性肺炎，未做细菌学和组织学检查')
    assert result_conflicts(BASE + '阳性', BASE + '未证实')
    assert not result_conflicts('痰培养阳性伴痰镜检阴性', '痰镜检(-)')
    for text in ('结核性肺炎，未做痰培养', '结核性肺炎，痰培养未证实', BASE + '(++)', 'A16.1+', '未见痰培养阳性'):
        assert result_name_key(text) is None
        assert result_queries(text) == [text.replace('，', ',')]


@pytest.mark.parametrize('spellings,source_status', [(['(+)'], '阳性'), (['阳性'], '(+)'), (['阳性', '(+)'], '阳性')])
def test_smart_recalls_both_spellings_without_crossing_test_status(settings, excel, spellings, source_status, monkeypatch):
    from app.repositories.metadata import MetadataRepository
    from app.services.importer import ExcelImporter

    settings.retrieval['keyword_top_k'] = 1
    book = load_workbook(excel)
    sheet = book.worksheets[0]
    for i, (code, suffix) in enumerate(zip(['A15.000', 'A15.001', 'A16.000', 'A16.001'], spellings + ['阴性', '未做'])):
        name = BASE + suffix
        sheet.append([code, '', name, code, name, ''])
    book.save(excel)
    repo = MetadataRepository(settings.path(settings.data['database']))
    ExcelImporter(repo).run(excel, 'test')
    service = Services(settings)
    monkeypatch.setattr(service.vectors, 'search', lambda *a, **k: [
        {**row, 'vector_score': .99}
        for row in repo.all('disease', 'test') if row['clinical_name'].endswith(('阴性','未做'))])
    source = '结核性肺炎痰培养' + source_status
    term = BASE + source_status
    seen = []

    def handler(payload):
        if 'references' not in payload:
            return {'disease': [pair(source, term)], 'operation': []}
        ref = payload['references'][0]
        seen.append(ref)
        return {'results': [{'reference_id': ref['reference_id'], 'candidate_id': ref['candidates'][0]['candidate_id'],
                             'input_text': source, 'status': 'recommended', 'reason': '检查结果匹配', 'missing_information': []}]}

    # Use the real selector with a simulated LLM response; no external traffic.
    llm = mock_llm(settings, handler)
    service.medical_extractor = MedicalTextExtractor(llm)
    service.coding.llm = llm
    try:
        with TestClient(create_app(settings, service)) as client:
            response = client.post('/api/v1/coding/recommend-extracted', headers=HEADERS,
                                   json={'text': source, 'enable_rerank': False})
        assert response.status_code == 200, response.text
        item, = response.json()['results']
        assert item['source_text'] == source and item['search_term'] == term
        assert len(seen) == 1
        assert {c['clinical_name'] for c in seen[0]['candidates']} == {BASE + suffix for suffix in spellings}
        assert {c['clinical_name'] for c in item['candidates']} == {BASE + suffix for suffix in spellings}
        if len(spellings) > 1:
            assert item['clinical'] is None and item['recommendation']['status'] == 'need_review'
        else:
            assert item['clinical']['code'] == 'A15.000'
    finally:
        llm.close()


def test_unlocated_term_still_reaches_real_selector(settings, repo, monkeypatch):
    service = Services(settings)
    monkeypatch.setattr(service.vectors, 'search', lambda *a, **k: [])
    source = '我血糖有点高'
    term = '2型糖尿病'

    def handler(payload):
        if 'references' not in payload:
            return {'disease': [pair('模型拼接的原文', term)], 'operation': []}
        ref, = payload['references']
        assert ref['source_text'] is None and ref['search_term'] == term
        return {'results': [{'reference_id': ref['reference_id'], 'candidate_id': ref['candidates'][0]['candidate_id'],
                             'input_text': term, 'status': 'need_review', 'reason': '来源需核对', 'missing_information': []}]}

    llm = mock_llm(settings, handler)
    service.medical_extractor = MedicalTextExtractor(llm)
    service.coding.llm = llm
    try:
        with TestClient(create_app(settings, service)) as client:
            response = client.post('/api/v1/coding/recommend-extracted', headers=HEADERS,
                                   json={'text': source, 'enable_rerank': False})
        assert response.status_code == 200, response.text
        data = response.json()
        item, = data['results']
        assert item['search_term'] == term and item['source_text'] is None and not item['source_located']
        assert not item['recommendation']['evidence'] and item['match_method'] == 'retrieval'
        assert item['clinical']['code'] == 'E11.900x001'
        assert [w['code'] for w in data['warnings']] == ['extraction_term_unverified']
    finally:
        llm.close()


def test_frontend_displays_standard_term_and_escapes_original():
    from frontend.gradio_app import extraction_view, status_view

    html = extraction_view({'disease': ['甲状腺功能减退'], 'terms': {'disease': [
        {'source_text': '<甲减>', 'search_term': '甲状腺功能减退', 'source_located': True},
        {'source_text': None, 'search_term': '待核对名称', 'source_located': False},
    ]}})
    assert '查看原文依据' in html and '&lt;甲减&gt;' in html and '<甲减>' not in html
    assert '未定位，请人工核对' in html
    assert '甲状腺功能减退' in status_view([{'input_text': '甲减', 'search_term': '甲状腺功能减退'}])


def test_keeps_original_span_and_safeguards_result_when_normalizing(settings):
    source = '结核性肺炎痰培养阳性。还需编码属于病理性的赌博行为。还需编码甲减。'
    payload = {'disease': [pair('结核性肺炎痰培养阳性', BASE + '阴性'),
                           pair('病理性的赌博行为', '病理性赌博'), pair('甲减', '甲减')], 'operation': []}
    llm = mock_llm(settings, lambda _: payload)
    try:
        result = MedicalTextExtractor(llm).extract(source)
        assert result.disease == ['结核性肺炎痰培养阳性', '病理性赌博', '甲状腺功能减退']
        assert [item['source_text'] for item in result.terms['disease']] == [entry['source_text'] for entry in payload['disease']]
        assert not result.unverified
    finally:
        llm.close()
