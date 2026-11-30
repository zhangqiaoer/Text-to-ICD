import json

import httpx
import pytest
from fastapi.testclient import TestClient
from openpyxl import load_workbook

from app.main import create_app
from app.services.container import Services
from app.services.lab_result import result_name_key, result_conflicts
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



def test_unperformed_combined_tests_match_the_whole_diagnosis():
    source = '肺结核，细菌学和组织学检查都没做'
    standard = '肺结核，未做细菌学和组织学检查'
    assert result_name_key(source) == result_name_key(standard)
    assert result_name_key(source) != result_name_key('肺结核，细菌学检查阴性')



def test_exact_target_matches_binary_result_spellings(settings, repo):
    from app.services.container import Services

    with repo.connection() as db:
        db.execute("UPDATE records SET clinical_name=? WHERE clinical_code=?",
                   ('结核性肺炎痰培养阳性', 'A00.000'))
    services = Services(settings)
    try:
        exact = services.retrieval.exact_target
        assert [row['clinical_code'] for row in exact(
            '结核性肺炎痰培养（＋）', 'disease', 'test')] == ['A00.000']
        assert not exact('结核性肺炎痰培养(-)', 'disease', 'test')
        assert not exact('结核性肺炎痰培养(++)', 'disease', 'test')
    finally:
        services.close()
