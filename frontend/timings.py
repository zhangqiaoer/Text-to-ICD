"""Non-overlapping request phases; parallel recall paths are displayed as children."""
DETAILS={
    'keyword_search_ms':[('keyword_lock_wait_ms','关键词快照锁等待'),('keyword_postings_ms','分词与倒排文档筛选'),
                         ('keyword_scoring_ms','BM25 命中文档批量评分'),('keyword_exact_matching_ms','编码前缀树精确匹配'),('keyword_ranking_ms','命中文档排序')],
    'vector_retrieval_ms':[('vector_lock_wait_ms','向量锁等待'),('vector_validation_ms','向量版本校验'),
                           ('vector_connection_load_ms','Milvus 连接、Schema 检查与集合加载'),('embedding_ms','查询 Embedding'),
                           ('vector_search_ms','Milvus 向量查询'),('vector_hydration_ms','命中 ID 元数据读取')],
}

def timing_view(data,client_ms):
    rows=[]
    total=data['processing_time_ms']
    timings=data.get('timings',{})
    def add(scope,target,label,value,denominator,description):
        rows.append([scope,target,label,value,round(value/denominator*100,2) if value is not None and denominator else None,
                     description if value is not None else '未执行/无计时记录'])
    add('总览','全部目标','页面服务到 API 往返',round(client_ms,3),None,'不含浏览器渲染或 Gradio 队列等待')
    add('总览','全部目标','后端编码处理',total,None,'智能编码包含抽取及读锁等待；常规编码不含读锁等待' if data.get('processing_mode')=='llm_extract' else '不含数据读锁等待')
    add('总览','全部目标','API 数据读锁等待',timings.get('data_lock_wait_ms'),None,'导入或重建任务执行时可能等待')
    add('总览','全部目标','API 处理含读锁等待',timings.get('request_total_ms'),None,'不含请求校验和响应序列化')
    add('总览','全部目标','所有目标检索与映射合计',timings.get('targets_total_ms'),None,'包含检索与结果映射；不含一次性批量 LLM，不作为额外阶段相加')
    request_phases=([('extraction_ms','LLM 医学术语抽取'),('data_lock_wait_ms','数据读锁等待')] if data.get('processing_mode')=='llm_extract' else [])+[('text_processing_ms','目标准备与校验' if data.get('processing_mode')=='llm_extract' else '文本清理与本地规则切分'),('retrieval_total_ms','全部检索参考收集'),
                    ('llm_ms','LLM 一次性批量选码'),('mapping_total_ms','全部结果医保映射与组装'),('request_other_ms','请求其他处理')]
    for key,label in request_phases: add('请求阶段','全部目标',label,timings.get(key),total,'互斥阶段；占后端编码处理耗时')
    aggregate={}
    details={}
    # Each reference is timed once even if the LLM returns multiple diagnoses from it.
    for group in data.get('retrievals',[]):
        name=group['reference_id']+' '+group['query'][:60]
        stages=group['timings']
        duration=stages.get('retrieval_total_ms')
        add('参考总计',name,'参考检索合计',duration,None,'检索先完成，再统一调用 LLM')
        for key,label in [('hybrid_recall_ms','BM25 与向量并行召回'),('fusion_ms','RRF 融合'),('reranker_ms','Reranker 精排'),('retrieval_other_ms','检索其他处理')]:
            add('参考阶段',name,label,stages.get(key),duration,'父阶段包含子阶段，不重复相加')
        hybrid=stages.get('hybrid_recall_ms')
        for key,label in [('keyword_search_ms','关键词检索'),('vector_retrieval_ms','向量召回整体')]:
            value=stages.get(key)
            add('并行分支',name,label,value,hybrid,'两条路径并行重叠；分支耗时之和可以超过并行墙钟时间')
            for child,title in DETAILS[key]:
                if child in stages:
                    details[child]=details.get(child,0)+stages[child]
                    add('阶段细分',name,title,stages[child],value,'占所属分支耗时，已包含于父阶段')
        aggregate['reranker_ms']=aggregate.get('reranker_ms',0)+stages.get('reranker_ms',0)
    for i,result in enumerate(data.get('results',[]),1):
        name=f"{i}. {(' / '.join(result.get('source_texts', [])) or result.get('input_text', ''))[:60]}"
        stages=result.get('timings',{})
        duration=stages.get('target_total_ms')
        add('结果总计',name,'结果映射与组装',duration,None,'共享检索和批量 LLM 单独计时，不在每条结果中重复')
        for key,label in [('mapping_ms','最终编码医保映射'),('candidate_mapping_ms','候选医保映射'),('target_other_ms','结果其他处理')]:
            add('结果阶段',name,label,stages.get(key),duration,'占本条结果映射与组装耗时')
    active={key:timings[key] for key,_ in request_phases if timings.get(key,0)>0}
    notes=[]
    if active:
        slow=max(active,key=active.get)
        label=dict(request_phases)[slow]
        notes.append(f'本次最耗时处理阶段为 **{label}**：{active[slow]:.2f} ms，占后端总耗时的 {active[slow]/total*100 if total else 0:.1f}%。')
    notes.append('BM25 在应用启动时预建，查询仅对倒排命中文档调用 get_batch_scores；临床编码使用前缀树精确匹配，不再逐条构造全库正则。数据更新时仅刷新变化数据集。')
    if details.get('keyword_scoring_ms',0): notes.append(f"BM25 命中文档评分累计 {details['keyword_scoring_ms']:.2f} ms；通用词命中文档较多时评分集合仍会增大。")
    if timings.get('llm_ms') is not None:
        notes.append('本次在检索完成后统一调用一次 LLM，原文与临床参考一次输入、全部编码一次输出；LLM 阶段不包含在每个结果的耗时中，失败也不追加重试请求。')
    if len(data.get('retrievals',[]))>1: notes.append('不同参考组目前顺序收集，每组内部 BM25 与向量并行；auto 模式开启 LLM 时同时检索疾病和手术，覆盖混合描述。')
    if details.get('vector_connection_load_ms',0)>50: notes.append('本次 Milvus 连接/集合加载耗时较高，首次访问可能包含初始化成本，后续可复用连接和已加载集合。')
    if timings.get('data_lock_wait_ms',0)>10 or details.get('vector_lock_wait_ms',0)>10: notes.append('观察到锁等待；请结合并发请求或导入/重建任务排查。')
    remote=aggregate.get('reranker_ms',0)+details.get('embedding_ms',0)+timings.get('llm_ms',0)+timings.get('extraction_ms',0)
    if remote: notes.append(f'模型相关阶段累计 {remote:.2f} ms，包含 HTTP 往返及响应处理；无法仅凭客户端计时区分服务端排队和推理。')
    notes.append('父子阶段、并行分支不能重复求和；未执行阶段为空，不表示实际耗时为 0。')
    return rows,'\n\n'.join(notes)
