import re
import threading
from app.services.retrieval import RetrievalService
from app.core.logging import request_id
from tests.test_retrieval import Vectors,Reranker

def test_startup_index_once_and_only_score_posting_hits(settings,repo,monkeypatch):
    r=RetrievalService(settings,repo,Vectors(),Reranker())
    try:
        snapshot=r.cache[('disease','test')]
        calls=[]
        original=snapshot.bm25.get_batch_scores
        def batch(tokens,ids):
            calls.append(list(ids))
            return original(tokens,ids)
        monkeypatch.setattr(snapshot.bm25,'get_batch_scores',batch)
        monkeypatch.setattr(snapshot.bm25,'get_scores',lambda *a:(_ for _ in ()).throw(AssertionError('full corpus scoring forbidden')))
        monkeypatch.setattr(repo,'all',lambda *a:(_ for _ in ()).throw(AssertionError('query must not reload corpus')))
        monkeypatch.setattr(repo,'fingerprint',lambda *a:(_ for _ in ()).throw(AssertionError('query must not fingerprint corpus')))
        for _ in range(2): assert r.keyword('2型糖尿病','disease','test',5)[0]['clinical_code']=='E11.900x001'
        assert len(calls)==2 and all(len(ids)==1 for ids in calls)
        assert r.cache[('disease','test')] is snapshot
        assert r.keyword('xyz-no-hit','disease','test',5)==[]
        assert len(calls)==2
    finally: r.close()

def test_import_refreshes_only_changed_dataset(settings,repo,excel):
    from app.services.container import Services
    from openpyxl import load_workbook
    s=Services(settings)
    try:
        disease=s.retrieval.cache[('disease','test')]
        procedure=s.retrieval.cache[('procedure','test')]
        assert s.import_excel(excel,'test','incremental')['keyword_indexes']['built_datasets']==0
        assert s.retrieval.cache[('disease','test')] is disease
        w=load_workbook(excel)
        w.worksheets[0].append(['B00.000','','新疾病','B00.000','新疾病',''])
        w.save(excel)
        assert s.import_excel(excel,'test','incremental')['keyword_indexes']['built_datasets']==1
        assert s.retrieval.cache[('procedure','test')] is procedure
        assert not s.retrieval.keyword('B00.000','disease','test',5)
        assert s.retrieval.exact_target('B00.000','disease','test')
    finally: s.close()

def test_exact_code_trie_preserves_boundaries_and_combination_codes():
    codes=['E11.900','E11.900x001','00.0100x001','A23.903+N16.0*','N16.0*']
    trie={}
    for i,code in enumerate(codes):
        node=trie
        for char in code.lower(): node=node.setdefault(char,{})
        node.setdefault(None,[]).append(i)
    for text in ['E11.900x001','e11.900','00.0100x001','A23.903+N16.0*','诊断 E11.900、N16.0*','XE11.900','E11.9009','E11.900+']:
        expected={i for i,c in enumerate(codes) if re.search(r'(?<![A-Za-z0-9.])'+re.escape(c)+r'(?![A-Za-z0-9.*+])',text,re.I)}
        assert RetrievalService.exact_positions(text,trie)==expected

def test_keyword_and_vector_paths_execute_concurrently_with_context(settings,repo,monkeypatch):
    gate=threading.Barrier(2,timeout=5)
    entered=[]
    def path(name):
        assert request_id.get()=='trace-concurrent'
        entered.append(name)
        gate.wait()
        return []
    class Vector:
        def search(self,*args): return path('vector')
    r=RetrievalService(settings,repo,Vector(),Reranker())
    monkeypatch.setattr(r,'keyword',lambda *args:path('keyword'))
    token=request_id.set('trace-concurrent')
    try:
        rows,warnings,t=r.search('x','disease','test',False)
        assert set(entered)=={'keyword','vector'} and rows==[] and warnings==[]
        assert t['hybrid_recall_ms']>=max(t['keyword_search_ms'],t['vector_retrieval_ms'])
    finally: request_id.reset(token);r.close()
