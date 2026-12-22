"""混合检索服务：结合 SQLite 精确查码、BM25 关键词检索、Milvus 向量召回、RRF 融合与 Rerank 重排。"""

from app.services.text import normalize, numeric_name_key, numeric_query_variants
from app.services.lab_result import result_name_key, binary_result_key
import contextvars
import re
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from app.core.errors import ServiceError
from app.core.logging import timed, timed_lock, event
from app.repositories.metadata import digest
from app.repositories.milvus import clinical_text
from app.services.fusion import rrf

ASCII_CODE=re.compile(r'[A-Za-z0-9.]')
ASCII_CODE_END=re.compile(r'[A-Za-z0-9.*+]')

@dataclass(frozen=True)
class KeywordIndex:
    fingerprint: str
    rows: tuple
    bm25: object
    postings: dict
    names: dict
    code_trie: dict
    result_names: dict
    numeric_names: dict = field(default_factory=dict)
    binary_names: dict = field(default_factory=dict)

class RetrievalService:
    def __init__(self, settings, metadata, vectors, reranker):
        import jieba
        self.settings,self.meta,self.vectors,self.reranker=settings,metadata,vectors,reranker
        self.cache={}
        self.lock=threading.RLock()
        self.tokenizer=jieba.Tokenizer()
        self.tokenizer.initialize()
        path=settings.retrieval.get('user_dictionary')
        if path: self.tokenizer.load_userdict(str(settings.path(path)))
        self.pool=ThreadPoolExecutor(max_workers=2,thread_name_prefix='hybrid-recall')
        # Build before serving requests. Queries never build or fingerprint indexes.
        try: self.preload()
        except BaseException:
            self.pool.shutdown(wait=True)
            raise

    def tokenize(self,text):
        text=numeric_name_key(text).lower()
        for src,dst in self.settings.retrieval.get('synonyms',{}).items(): text=text.replace(src.lower(),dst.lower())
        words=[w.strip() for w in self.tokenizer.cut(text) if re.search(r'[\w\u4e00-\u9fff]',w)]
        chinese=''.join(re.findall(r'[\u4e00-\u9fff]',text))
        # Keep the number and its qualifier together even if Jieba splits them.
        qualifiers = re.findall(r'(?<![A-Za-z0-9.\-~至])[0-7][型级期度]', text)
        words.extend(token for token in qualifiers if token not in words)
        return words+[chinese[i:i+2] for i in range(len(chinese)-1)]

    def preload(self,version=None):
        from rank_bm25 import BM25Plus
        datasets=self.meta.statistics()['datasets']
        active=set()
        built=0
        with self.lock:
            for dataset in datasets:
                kind,source=dataset['coding_type'],dataset['source_version']
                if version is not None and source!=version: continue
                key=(kind,source)
                active.add(key)
                rows=self.meta.all(kind,source)
                fingerprint=digest([r['id'] for r in rows])
                if key in self.cache and self.cache[key].fingerprint==fingerprint: continue
                clock={}
                with timed('keyword_index_build',clock):
                    corpus=[self.tokenize(r['clinical_name']) for r in rows]
                    postings,names,trie,result_names,numeric_names,binary_names={},{},{},{},{},{}
                    for i,(row,tokens) in enumerate(zip(rows,corpus)):
                        for token in set(tokens): postings.setdefault(token,set()).add(i)
                        name = normalize(row['clinical_name'])
                        names.setdefault(name,[]).append(i)
                        numeric_key = numeric_name_key(name)
                        numeric_names.setdefault(numeric_key,[]).append(i)
                        binary_key = binary_result_key(numeric_key)
                        if binary_key is not None:
                            binary_names.setdefault(binary_key, []).append(i)
                        status_key=result_name_key(row['clinical_name']) if kind=='disease' else None
                        if status_key: result_names.setdefault(status_key,[]).append(i)
                        node=trie
                        for char in normalize(row['clinical_code']).lower(): node=node.setdefault(char,{})
                        node.setdefault(None,[]).append(i)
                    bm25=BM25Plus(corpus,delta=0) if corpus and any(corpus) else None
                    self.cache[key]=KeywordIndex(fingerprint,tuple(rows),bm25,
                                                 {k:frozenset(v) for k,v in postings.items()},names,trie,result_names,numeric_names,binary_names)
                    built+=1
                event('keyword_index_ready',coding_type=kind,record_count=len(rows))
            for key in list(self.cache):
                if (version is None or key[1]==version) and key not in active: del self.cache[key]
        return {'built_datasets':built,'loaded_datasets':len(self.cache)}

    def exact_target(self, text, kind, version):
        key=normalize(text)
        with self.lock:
            index=self.cache.get((kind,version))
        if index is None:return []
        positions=set(index.names.get(key,()))
        for variant in numeric_query_variants(text):
            positions.update(index.names.get(normalize(variant), ()))
        positions.update(index.numeric_names.get(numeric_name_key(key),()))
        binary_key = binary_result_key(numeric_name_key(key))
        if binary_key is not None:
            positions.update(index.binary_names.get(binary_key, ()))
        node=index.code_trie
        for char in key.lower():
            node=node.get(char,{})
        positions.update(node.get(None,()))
        return [dict(index.rows[i]) for i in sorted(positions)]

    def equivalent_result_names(self, text, kind, version):
        key = result_name_key(text)
        if not key:
            return []
        with self.lock:
            index = self.cache.get((kind, version))
        return [dict(index.rows[i]) for i in index.result_names.get(key, ())] if index else []

    @staticmethod
    def exact_positions(text,trie):
        positions=set()
        lowered=text.lower()
        for start,char in enumerate(lowered):
            if start and ASCII_CODE.fullmatch(lowered[start-1]): continue
            node=trie.get(char)
            end=start+1
            while node is not None:
                if None in node and (end==len(lowered) or not ASCII_CODE_END.fullmatch(lowered[end])):
                    positions.update(node[None])
                if end==len(lowered): break
                node=node.get(lowered[end]);end+=1
        return positions

    def keyword(self,text,kind,version,limit,timings=None):
        timings=timings if timings is not None else {}
        with timed_lock(self.lock,'keyword_lock_wait',timings): index=self.cache.get((kind,version))
        if index is None: return []
        with timed('keyword_postings',timings):
            tokens=self.tokenize(text)
            matched=set()
            for token in set(tokens):
                matched.update(index.postings.get(token,()))
            ids=sorted(matched)
        with timed('keyword_scoring',timings):
            values=index.bm25.get_batch_scores(tokens,ids) if index.bm25 is not None and ids else [0.]*len(ids)
            scores=dict(zip(ids,values))
        with timed('keyword_ranking',timings):
            ids.sort(key=lambda i:(-scores[i],index.rows[i]['id']))
            return [{**index.rows[i],'keyword_score':float(scores[i]),'exact_code':False,'exact_name':False}
                    for i in ids[:limit] if scores[i]>0]

    def _path(self,path,text,kind,version):
        timings={}
        try:
            if path=='keyword':
                with timed('keyword_search',timings): rows=self.keyword(text,kind,version,self.settings.retrieval['keyword_top_k'],timings)
            else:
                with timed('vector_retrieval',timings): rows=self.vectors.search(text,kind,version,self.settings.retrieval.get('vector_top_k'),timings)
            return rows,timings,None
        except ServiceError as exc: return [],timings,{'code':exc.code,'message':exc.message}
        except Exception as exc:
            event('retrieval_path_failed',path=path,error_type=type(exc).__name__)
            return [],timings,{'code':path+'_search_failed','message':'检索路径执行失败，请检查索引和服务状态'}

    def search(self,text,kind,version,enable_rerank=True):
        cfg=self.settings.retrieval
        timings,warnings={},[]
        with timed('hybrid_recall',timings):
            futures=[self.pool.submit(contextvars.copy_context().run,self._path,path,text,kind,version) for path in ('keyword','vector')]
            paths=[f.result() for f in futures]
        for _,stages,error in paths:
            timings.update(stages)
            if error: warnings.append(error)
        with timed('fusion',timings):
            candidates=rrf({'keyword':paths[0][0],'vector':paths[1][0]},cfg['rrf_k'])[:cfg.get('fusion_top_k')]
            for c in candidates: c['searchable_text']=clinical_text(c)
        if enable_rerank and candidates:
            try:
                with timed('reranker',timings): candidates=self.reranker.rank(text,candidates)
            except ServiceError as exc: warnings.append({'code':exc.code,'message':exc.message})
        candidates.sort(key=lambda x:not x.get('exact_code',False))
        for i,c in enumerate(candidates,1): c['final_rank']=i
        return candidates,warnings,timings

    def close(self): self.pool.shutdown(wait=True)

    def invalidate(self,version):
        with self.lock:
            self.cache={key:value for key,value in self.cache.items() if key[1]!=version}
