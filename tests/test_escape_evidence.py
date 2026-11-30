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
    body = {'results': [{'reference_id': '0:disease', 'candidate_id': '1',
                         'input_text': '再燃性斑疹伤寒[布里尔病]', 'status': 'recommended',
                         'reason': 'ok', 'missing_information': []}]}
    service = LLMService(settings.llm, httpx.Client(transport=httpx.MockTransport(lambda r: _response(body))))
    settings.llm.base_url = 'http://model/v1'
    settings.llm.model = 'test'
    try:
        text = '• 再燃性斑疹伤寒\\[布里尔病\\]'
        refs = [{'reference_id': '0:disease', 'source_text': text, 'coding_type': 'disease',
                 'candidates': [{'id': 'cand1', 'clinical_name': '再燃性斑疹伤寒\\[布里尔病\\]'}]}]
        decisions = service.decide_many(text, refs)
        assert decisions[0].status == 'recommended'
    finally:
        service.close()
