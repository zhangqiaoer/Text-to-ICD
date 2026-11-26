#!/usr/bin/env python3
"""Compare full-corpus dense retrieval text templates and a fixed reranker.
Run from the project root: .venv-linux/bin/python test/evaluate_embeddings.py
"""
import argparse,csv,hashlib,json,sys,time
from collections import defaultdict
from pathlib import Path
import numpy as np
ROOT=Path(__file__).resolve().parent.parent
sys.path.insert(0,str(ROOT))
from app.core.config import get_settings
from app.repositories.metadata import MetadataRepository
from app.repositories.milvus import clinical_text
from app.services.embedding import EmbeddingService
from app.services.reranker import RerankerService

def baseline_template(r):
    kind = '疾病' if r['coding_type']=='disease' else '手术'
    return f"编码类型：{kind}；临床名称：{r['clinical_name']}；附加信息：{r['additional_code']}"

SCHEMES={'current_template':baseline_template,'clinical_name_only':lambda r:r['clinical_name']}
def write_csv(path,rows):
    with path.open('w',encoding='utf-8-sig',newline='') as f:
        writer=csv.DictWriter(f,fieldnames=list(rows[0]));writer.writeheader();writer.writerows(rows)
def norm(a):
    a=np.asarray(a,dtype=np.float32); lengths=np.linalg.norm(a,axis=1,keepdims=True)
    if not np.all(np.isfinite(a)) or np.any(lengths==0): raise ValueError('Invalid embeddings')
    return a/lengths
def unique_ranks(rows,order):
    seen=set(); out=[]
    for idx in order:
        r=rows[int(idx)]; key=r['clinical_code']
        if key not in seen: out.append(r);seen.add(key)
    return out
def rank_of(rows,code):
    return next((i for i,r in enumerate(rows,1) if r['clinical_code']==code),None)
def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--dataset',default=str(ROOT/'test/evaluation_set_20.csv'))
    ap.add_argument('--output-dir',default=str(ROOT/'test/results'))
    ap.add_argument('--cache-dir',default=str(ROOT/'test/vector_cache'))
    ap.add_argument('--rerank-pool',type=int,default=20,help='Number of dense candidates sent to reranker')
    ap.add_argument('--batch-size',type=int,default=64)
    ap.add_argument('--refresh-cache',action='store_true')
    args=ap.parse_args()
    if args.rerank_pool<10 or args.batch_size<1: ap.error('rerank-pool >= 10 and batch-size >= 1 required')
    cases=list(csv.DictReader(Path(args.dataset).open(encoding='utf-8-sig',newline='')))
    if not cases: raise ValueError('Empty dataset')
    cfg=get_settings(); repo=MetadataRepository(cfg.path(cfg.data['database'])); emb=EmbeddingService(cfg.embedding); reranker=RerankerService(cfg.reranker)
    out=Path(args.output_dir);out.mkdir(parents=True,exist_ok=True);cache=Path(args.cache_dir);cache.mkdir(parents=True,exist_ok=True)
    details=[]; started=time.time()
    try:
        for kind,version in sorted({(c['coding_type'],c['source_version']) for c in cases}):
            subset=[c for c in cases if c['coding_type']==kind and c['source_version']==version]
            rows=repo.all(kind,version)
            if not rows: raise ValueError(f'No records: {kind} {version}')
            ids={r['id'] for r in rows}
            for c in subset:
                if c['record_id'] not in ids or not any(r['id']==c['record_id'] and r['clinical_code']==c['expected_clinical_code'] for r in rows): raise ValueError(f"Dataset label mismatch: {c['case_id']}")
            qvectors=norm(emb.encode([c['query'] for c in subset]))
            for scheme,template in SCHEMES.items():
                fingerprint=hashlib.sha256(json.dumps({'scheme':scheme,'texts':[template(r) for r in rows],'ids':[r['id'] for r in rows],'model':cfg.embedding.model,'base_url':cfg.embedding.base_url,'revision':cfg.embedding.revision,'dimension':cfg.embedding.dimension},ensure_ascii=False,sort_keys=True).encode()).hexdigest()
                file=cache/(fingerprint+'.npy')
                if file.exists() and not args.refresh_cache:
                    matrix=np.load(file,mmap_mode='r');print(f'Using cache {kind} {scheme}: {len(rows)} records',flush=True)
                else:
                    temp=cache/(fingerprint+'.partial.npy');matrix=None
                    for start in range(0,len(rows),args.batch_size):
                        vectors=norm(emb.encode([template(r) for r in rows[start:start+args.batch_size]]))
                        if matrix is None: matrix=np.lib.format.open_memmap(temp,mode='w+',dtype='float32',shape=(len(rows),vectors.shape[1]))
                        matrix[start:start+len(vectors)]=vectors
                        if start%(args.batch_size*25)==0: print(f'{kind} {scheme}: {min(start+len(vectors),len(rows))}/{len(rows)}',flush=True)
                    matrix.flush();del matrix;temp.replace(file);matrix=np.load(file,mmap_mode='r')
                if matrix.shape!=(len(rows),qvectors.shape[1]): raise ValueError('Cached vector shape mismatch')
                for c,q in zip(subset,qvectors):
                    scores=matrix@q; order=np.argsort(-scores,kind='stable');dense=unique_ranks(rows,order)
                    before=rank_of(dense,c['expected_clinical_code']);pool=dense[:args.rerank_pool]
                    # Hold reranker document format fixed across embedding schemes.
                    candidates=[{**r,'searchable_text':baseline_template(r)} for r in pool]
                    ranked=reranker.rank(c['query'],candidates);after=rank_of(ranked,c['expected_clinical_code'])
                    base={k:c.get(k,'') for k in ('case_id','coding_type','query','query_type','expected_clinical_name','expected_clinical_code','insurance_code','insurance_name','source_version','label_status')}
                    details.append({**base,'scheme':scheme,'corpus_size':len(rows),'dense_rank':before,'dense_top5':int(before is not None and before<=5),'dense_top10':int(before is not None and before<=10),'rerank_pool':len(pool),'rerank_rank':after or '', 'rerank_top5':int(after is not None and after<=5),'rerank_top10':int(after is not None and after<=10),'dense_top1_code':dense[0]['clinical_code'],'dense_top1_name':dense[0]['clinical_name'],'rerank_top1_code':ranked[0]['clinical_code'],'rerank_top1_name':ranked[0]['clinical_name'],'rerank_candidates':json.dumps([{'code':r['clinical_code'],'name':r['clinical_name'],'score':r['reranker_score']} for r in ranked[:10]],ensure_ascii=False)})
                    print(f"{c['case_id']} {scheme}: dense={before} rerank={after}",flush=True)
        summary=[]
        groups=defaultdict(list)
        for d in details:
            groups[(d['scheme'],'all')].append(d);groups[(d['scheme'],d['coding_type'])].append(d);groups[(d['scheme'],'type:'+d['query_type'])].append(d)
        for (scheme,group),items in sorted(groups.items()):
            summary.append({'scheme':scheme,'group':group,'count':len(items),**{k:round(sum(x[k] for x in items)/len(items),4) for k in ('dense_top5','dense_top10','rerank_top5','rerank_top10')}})
        write_csv(out/'per_case.csv',details);write_csv(out/'summary.csv',summary)
        metadata={'dataset':str(Path(args.dataset).resolve()),'dataset_sha256':hashlib.sha256(Path(args.dataset).read_bytes()).hexdigest(),'count':len(cases),'embedding_model':cfg.embedding.model,'embedding_revision':cfg.embedding.revision,'reranker_model':cfg.reranker.model,'retrieval':'full corpus cosine similarity; unique code ranking','reranker':'fixed baseline template; dense top N only','rerank_pool':args.rerank_pool,'metric':'single labeled clinical code hit rate; not clinically validated','elapsed_seconds':round(time.time()-started,2)}
        (out/'run_metadata.json').write_text(json.dumps(metadata,ensure_ascii=False,indent=2),encoding='utf-8')
        print(json.dumps(summary,ensure_ascii=False,indent=2),flush=True)
    finally: emb.close();reranker.close()
if __name__=='__main__':main()
