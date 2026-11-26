import math
from app.models.schemas import CodingRequest
from tests.test_candidate_mapping import service
from frontend.timings import timing_view

def test_multi_target_timings_are_complete_non_overlapping(settings,repo):
    result=service(settings,repo).run(CodingRequest(text='诊断为2型糖尿病；已行腹腔镜胆囊切除术',enable_llm=False,enable_rerank=False,debug=True))
    totals=0
    for item in result['results']:
        t=item['timings']
        assert 'llm_ms' not in t and 'reranker_ms' not in t
        assert all(math.isfinite(v) and v>=0 for v in t.values())
        parents=['mapping_ms','candidate_mapping_ms','target_other_ms']
        assert abs(t['target_total_ms']-sum(t.get(k,0) for k in parents))<.02
        totals+=t['target_total_ms']
    assert result['timings']['targets_total_ms']>=totals
    for g in result['retrievals']:
        t=g['timings']
        assert abs(t['retrieval_total_ms']-sum(t[k] for k in ('hybrid_recall_ms','fusion_ms','retrieval_other_ms')))<.02
        assert t['hybrid_recall_ms']>=max(t['keyword_search_ms'],t['vector_retrieval_ms'])
    global_parts=['text_processing_ms','targets_total_ms','request_other_ms']
    assert abs(result['processing_time_ms']-sum(result['timings'][k] for k in global_parts))<.02
    assert all('keyword_index_build_ms' not in r['timings'] for r in result['retrievals'])
    warm=service(settings,repo)
    request=CodingRequest(text='诊断为2型糖尿病',enable_llm=False,enable_rerank=False,debug=True)
    warm.run(request)
    assert 'keyword_index_build_ms' not in warm.run(request)['retrievals'][0]['timings']

def test_ui_timing_breakdown_does_not_count_child_twice():
    data={'processing_time_ms':1000,'timings':{'text_processing_ms':10,'retrieval_total_ms':910,'mapping_total_ms':80,'targets_total_ms':990},
          'retrievals':[{'reference_id':'0:disease','query':'测试目标','timings':{'retrieval_total_ms':910,'hybrid_recall_ms':900,'keyword_search_ms':900,'keyword_exact_matching_ms':800,'vector_retrieval_ms':500,'fusion_ms':10}}],
          'results':[{'input_text':'测试目标','timings':{'target_total_ms':80,'candidate_mapping_ms':80}}]}
    rows,analysis=timing_view(data,1100)
    assert all(len(row)==6 for row in rows)
    row=next(r for r in rows if r[2]=='LLM 一次性批量选码')
    assert row[3] is None and row[-1]=='未执行/无计时记录'
    assert '全部检索参考收集' in analysis and '910.00' in analysis
    assert '1700' not in analysis
    assert next(r for r in rows if r[2]=='编码前缀树精确匹配')[4]==round(800/900*100,2)

def test_frontend_callback_returns_timing_table(settings,repo,monkeypatch):
    import frontend.gradio_app as ui
    response=service(settings,repo).run(CodingRequest(text='2型糖尿病',enable_llm=False,enable_rerank=False,debug=True))
    monkeypatch.setattr(ui,'api',lambda *args,**kwargs:response)
    result=ui.recommend('2型糖尿病','disease',5,False,False,'')
    assert len(result)==8 and result[3]
    assert '耗时' in result[4] and result[5] is response
