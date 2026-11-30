from app.models.schemas import CodingRequest
from app.services.coding import CodingService


class LowSimilarityRetrieval:
    def __init__(self, row):
        self.row = row
        self.calls = []

    def search(self, text, kind, *args):
        self.calls.append((text, kind))
        return [{**self.row, "vector_score": 0.64, "exact_code": False, "exact_name": False}], [], {}


class NoMatchLLM:
    def decide_many(self, text, refs):
        from app.models.schemas import BatchDecisionItem
        assert not any(ref['candidates'] or ref['whole_candidates'] for ref in refs)
        return [BatchDecisionItem(reference_id=refs[0]['reference_id'], candidate_id=None,
                                  input_text=text, status='no_match', reason='没有候选', missing_information=[])]


def test_medical_text_low_vector_similarity_filters_candidates_before_llm(settings, repo):
    settings.retrieval["medical_text_min_vector_score"] = 0.65
    row = repo.all("disease", "test")[0]
    result = CodingService(settings, repo, LowSimilarityRetrieval(row), NoMatchLLM()).run(
        CodingRequest(text="陌生医学术语", coding_type="disease", enable_llm=True)
    )
    assert result["results"][0]["recommendation"]["status"] == "no_match"
    assert result["results"][0]["clinical"] is None
    assert any(w["code"] == "low_vector_similarity" for w in result["warnings"])


def test_medical_text_threshold_can_be_disabled(settings, repo):
    settings.retrieval["medical_text_min_vector_score"] = None
    row = repo.all("disease", "test")[0]
    result = CodingService(settings, repo, LowSimilarityRetrieval(row), NoMatchLLM()).run(
        CodingRequest(text="陌生医学术语", coding_type="disease", enable_llm=False)
    )
    assert result["results"][0]["recommendation"]["status"] == "need_review"
