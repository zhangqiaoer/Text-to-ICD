def rrf(paths, k=60):
    merged = {}
    for path, candidates in paths.items():
        seen = set()
        for rank, row in enumerate(candidates, 1):
            identity = (row['coding_type'], row['source_version'], row['id'])
            if identity in seen: continue
            seen.add(identity)
            if identity not in merged:
                merged[identity] = {**row,'rrf_score':0.,'sources':[]}
            item = merged[identity]
            item['rrf_score'] += 1 / (k+rank)
            item['sources'].append(path)
            for key in ('keyword_score','vector_score','exact_code','exact_name'):
                if key in row: item[key] = row[key]
    result = sorted(merged.values(),key=lambda x:(not x.get('exact_code',False),-x['rrf_score'],x['clinical_code']))
    return [{**row,'rrf_rank':i} for i,row in enumerate(result,1)]
