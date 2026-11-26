"""A pure HTTP client: never opens the metadata or Lite database."""
import os
from html import escape
import time
import httpx
import gradio as gr
from app.core.config import api_base_url, get_settings
from frontend.timings import timing_view

BASE=api_base_url()

def api(method,path,body=None,key=''):
    with httpx.Client(timeout=600,trust_env=False) as client:
        r=client.request(method,BASE+path,json=body,headers={'X-API-Key':key or os.getenv('API_KEY','')})
        if r.status_code>=400: raise gr.Error(f'API {r.status_code}: {r.json().get("error",{}).get("message","请求失败")}')
        return r.json()

def extraction_view(extraction=None):
    if extraction is None:
        return '<div class="icd-empty">提交医学文本后，在这里查看 AI 抽取的术语。</div>'
    disease=extraction.get('disease') or []
    operation=extraction.get('operation') or []
    def tags(items, kind):
        if not items:
            return '<span class="icd-empty">未识别到术语</span>'
        return ''.join(f'<span class="icd-term icd-term-{kind}">{escape(str(item))}</span>' for item in items)
    evidence_rows = []
    for entries in extraction.get('terms', {}).values():
        for entry in entries:
            term = escape(entry['search_term'])
            source = escape(entry['source_text']) if entry['source_located'] else '未定位，请人工核对'
            evidence_rows.append(f'<li><strong>{term}</strong>：{source}</li>')
    evidence_html = ('<details><summary>查看原文依据</summary><ul>' + ''.join(evidence_rows) + '</ul></details>') if evidence_rows else ''
    badge='<span class="icd-badge icd-badge-success">识别完成</span>'
    return (f'<div class="icd-extract-head"><strong>AI 识别结果</strong>{badge}</div>'
            f'<div class="icd-extract-counts"><div><b>{len(disease)}</b><span>疾病术语</span></div>'
            f'<div><b>{len(operation)}</b><span>手术及操作</span></div></div>'
            f'<div class="icd-term-group"><strong>疾病</strong><div>{tags(disease,"disease")}</div></div>'
            f'<div class="icd-term-group"><strong>手术及操作</strong><div>{tags(operation,"operation")}</div></div>'
            + (f'<p class="icd-caption">以下术语未定位到原文依据，仍进入编码流程，请人工核对：{escape("、".join(str(x) for x in extraction.get("unverified") or []))}</p>' if extraction.get('unverified') else '')
            + evidence_html
            + '<p class="icd-caption">以上为术语抽取结果，编码及医保映射见下方。</p>')

def status_view(results):
    if not results:
        return '<div class="icd-empty">暂无编码结果</div>'
    labels={'recommended':('推荐','success'),'need_review':('待审核','review'),'no_match':('无匹配','neutral')}
    items=[]
    for result in results:
        status=(result.get('recommendation') or {}).get('status','')
        label,style=labels.get(status,('未知状态','neutral'))
        name=escape(str(result.get('search_term') or result.get('input_text') or '未命名目标'))
        items.append(f'<span class="icd-status-item">{name} <span class="icd-badge icd-badge-{style}">{label}</span></span>')
    return '<div class="icd-status-list">'+''.join(items)+'</div>'

def table_status(value, category):
    labels = {
        'mapped': ('已映射', 'success'), 'missing': ('未映射', 'neutral'),
        'not_selected': ('未选择', 'neutral'), 'missing_clinical': ('临床记录缺失', 'neutral'),
        'conflict': ('映射冲突', 'review'),
        'recommended': ('推荐', 'success'), 'need_review': ('待审核', 'review'),
        'no_match': ('无匹配', 'neutral')
    }
    label, style = labels.get(value, (str(value or '未知'), 'neutral'))
    return f'<span class="icd-badge icd-badge-{style}">{escape(label)}</span>'

def recommend(text,kind,k,rerank,llm,key="",mode="rules"):
    started=time.perf_counter()
    if mode == 'llm_extract': kind = 'auto'
    endpoint='/api/v1/coding/recommend-extracted' if mode=='llm_extract' else '/api/v1/coding/recommend'
    try:
        data=api('POST',endpoint,{'text':text,'coding_type':kind,'top_k':int(k),'enable_rerank':rerank,'enable_llm':llm,'debug':True},key)
    except Exception as exc:
        message=str(exc) if isinstance(exc, gr.Error) else '请求失败，请检查 API 服务和模型状态。'
        return [],[],message,[],'',{},'<span class="icd-badge icd-badge-error">识别失败</span><p class="icd-caption">请检查服务状态后重试。</p>','<span class="icd-badge icd-badge-error">请求失败</span>'
    client_ms=(time.perf_counter()-started)*1000
    rows,candidates=[],[]
    for r in data['results']:
        c,i,rec=r['clinical'] or {},r['insurance'],r['recommendation']
        label=r.get('search_term') if mode=='llm_extract' else None
        original=r.get('source_text') or r.get('original_text')
        if not original:
            original='未定位原文，请人工核对' if mode=='llm_extract' and r.get('source_located') is False else r['input_text']
        rows.append([original,r['coding_type'],c.get('code'),c.get('name'),i['code'],i['name'],table_status(i['mapping_status'],'mapping'),table_status(rec['status'],'recommendation'),rec['reason']])
        for candidate in r.get('candidates',[]):
            insurance=candidate.get('insurance',{})
            candidates.append([label or r['input_text'],candidate.get('clinical_code'),candidate.get('clinical_name'),
                               insurance.get('code'),insurance.get('name'),table_status(insurance.get('mapping_status'),'mapping')]+
                              [candidate.get(k) for k in ['keyword_score','vector_score','rrf_rank','reranker_score','final_rank']])
    timing_rows,analysis=timing_view(data,client_ms)
    status_text=f"后端 {data['processing_time_ms']} ms；API 往返 {client_ms:.2f} ms；状态 {data['status']}"
    if mode=='llm_extract':
        extraction=data.get('extraction',{})
        if data.get('extraction_fallback'):
            status_text+='；AI 未抽取术语，已使用原文精确查询'
        status_text+=f"；抽取疾病 {len(extraction.get('disease',[]))} 项，操作 {len(extraction.get('operation',[]))} 项"
        notes=[w.get('message','') for w in data.get('warnings') or [] if w.get('message') and w.get('code')!='extraction_empty_exact_fallback']
        if notes: status_text+='；'+'；'.join(dict.fromkeys(notes))
        if not data.get('results') and not notes and not data.get('extraction_fallback'):
            status_text+='；当前类型下无明确编码目标'
    extraction_html=extraction_view(data.get("extraction")) if mode=="llm_extract" else extraction_view()
    if data.get("extraction_fallback"):
        extraction_html += '<p class="icd-caption">AI 未抽取到术语，已使用单句原文精确查询编码库。</p>'
    return rows,candidates,status_text,timing_rows,analysis,data,extraction_html,status_view(data["results"])

def status(key=""):
    return {'database':api('GET','/api/v1/data/statistics',key=key),'models':api('GET','/api/v1/models/status',key=key)}

def build_ui():
    logo_path = os.path.join(os.path.dirname(__file__), '..', 'config', 'pku-logo.png')
    logo_path = os.path.abspath(logo_path)
    data_version = escape(str(get_settings().data['source_version']))
    with gr.Blocks(title='疾病与手术智能编码', fill_width=True) as demo:
        gr.HTML(f'''<header class="icd-topbar"><div class="icd-brand"><img class="icd-brand-logo" src="gradio_api/file={logo_path}" alt="北京大学标志"><div><strong>疾病与手术智能编码</strong><small>CLINICAL CODING · 湖北编码库</small></div></div><div class="icd-top-status"><strong>临床编码与医保映射</strong><span>疾病：ICD-10　·　手术：ICD-9-CM-3</span><span>数据版本：{data_version}</span></div></header>''',elem_id='icd-header')
        with gr.Column(elem_id='icd-workspace'):
            gr.HTML('''<div class="icd-intro"><span class="icd-eyebrow">ICD CODING · INTELLIGENT MATCHING</span><h1>疾病与手术编码查询</h1><p>输入诊断或手术操作描述，查看标准编码、医保映射与候选依据。</p></div>''')
            with gr.Row(elem_classes=['icd-layout']):
                with gr.Column(scale=4,min_width=320,elem_classes=['icd-card','icd-input-card']):
                    gr.HTML('<div class="icd-card-title"><span>01</span><strong>查询信息</strong></div>')
                    mode=gr.Dropdown([('常规编码（规则分段）','rules'),('智能编码（AI 术语抽取）','llm_extract')],value='rules',label='处理方式')
                    text=gr.Textbox(label='医学文本',lines=7,placeholder='输入疾病或手术名称，多个目标可分行或用分号分隔',elem_id='icd-text')
                    kind=gr.Dropdown([('自动识别','auto'),('疾病编码','disease'),('手术与操作编码','procedure')],value='auto',label='编码类型')
                    k=gr.Slider(1,30,value=5,step=1,label='展示候选数量')
                    with gr.Accordion('检索设置',open=False):
                        rerank=gr.Checkbox(True,label='启用 Reranker')
                        llm=gr.Checkbox(True,label='启用 LLM')
                        show_timings=gr.Checkbox(False,label='显示阶段耗时')
                    with gr.Row(elem_classes=['icd-buttons']):
                        run=gr.Button('开始编码查询',variant='primary',scale=3)
                        clear=gr.Button('清空',scale=1)
                    gr.Markdown('检索结果供编码人员审核。',elem_classes=['icd-note'])
                with gr.Column(scale=7,min_width=400,elem_classes=['icd-results']):
                    with gr.Column(visible=False,elem_classes=['icd-card']) as extraction_panel:
                        gr.HTML('<div class="icd-card-title"><span>02</span><strong>术语识别结果</strong></div>')
                        extraction_html=gr.HTML(extraction_view())
                    with gr.Column(elem_classes=['icd-card']):
                        gr.HTML('<div class="icd-card-title"><span>03</span><strong>编码与医保映射</strong></div>')
                        status_html=gr.HTML(status_view([]))
                        elapsed=gr.Textbox(label='执行状态',interactive=False,placeholder='输入医学文本后开始查询')
                        rows=gr.Dataframe(headers=['原始文本','类型','临床编码','临床名称','医保编码','医保名称','映射状态','推荐状态','理由'],interactive=False,label='推荐结果',elem_id='icd-recommendation-table',datatype=['str','str','str','str','str','str','html','html','str'])
                    with gr.Column(elem_classes=['icd-card']):
                        gr.HTML('<div class="icd-card-title"><span>04</span><strong>候选编码</strong></div><p class="icd-caption">保留候选及对应医保映射，供人工核对。</p>')
                        candidates=gr.Dataframe(datatype=['str','str','str','str','str','html','str','str','str','str','str'],label='候选临床编码及医保映射',headers=['目标','临床编码','临床名称','医保编码','医保名称','映射状态','BM25 分数','向量相似度','RRF 排名','Reranker 分数','最终排名'],interactive=False)
                    with gr.Group(visible=False) as timing_panel:
                        with gr.Column(elem_classes=['icd-card']):
                            gr.Markdown('### 阶段耗时\nBM25 与向量召回并行，LLM 在检索后批量选码。')
                            timing_table=gr.Dataframe(label='耗时明细（毫秒）',headers=['范围','目标','阶段','耗时(ms)','占比(%)','说明'],interactive=False)
                            analysis=gr.Markdown()
                    with gr.Accordion('证据、来源及详细结果',open=False):
                        detail=gr.JSON(label='完整 API 响应')
                    with gr.Accordion('数据库与模型状态',open=False):
                        check=gr.Button('刷新服务状态',size='sm')
                        states=gr.JSON(label='服务状态')
            gr.HTML('<footer class="icd-footer">临床编码及医保映射来自本地编码库　·　查询结果须结合原文审核</footer>')
        mode.change(lambda selected: (gr.update(placeholder=('输入完整医学文本，多个疾病或手术目标由 AI 自动识别提取' if selected == 'llm_extract' else '输入疾病或手术名称，多个目标可分行或用分号分隔')), gr.update(visible=selected != 'llm_extract', **({'value':'auto'} if selected == 'llm_extract' else {})), gr.update(visible=selected == 'llm_extract'), extraction_view(), status_view([]), [], [], '', [], '', {}), inputs=[mode], outputs=[text,kind,extraction_panel,extraction_html,status_html,rows,candidates,elapsed,timing_table,analysis,detail], queue=False, api_name=False)
        show_timings.change(lambda visible:gr.update(visible=visible),[show_timings],[timing_panel],queue=False,api_name=False)
        run.click(lambda: ([], [], '正在处理…', [], '', {}, '<div class="icd-empty">正在识别术语…</div>', status_view([])), outputs=[rows,candidates,elapsed,timing_table,analysis,detail,extraction_html,status_html], queue=False, api_name=False).then(lambda text,kind,k,rerank,llm,mode:recommend(text,kind,k,rerank,llm,mode=mode),[text,kind,k,rerank,llm,mode],[rows,candidates,elapsed,timing_table,analysis,detail,extraction_html,status_html])
        clear.click(lambda:('',[],[],'',[],'',{},extraction_view(),status_view([])),outputs=[text,rows,candidates,elapsed,timing_table,analysis,detail,extraction_html,status_html])
        check.click(status,None,[states])
    return demo

if __name__=='__main__':
    ui=get_settings().ui
    build_ui().queue().launch(server_name=os.getenv('GRADIO_SERVER_NAME') or ui['host'],
                             server_port=int(os.getenv('GRADIO_SERVER_PORT') or ui['port']),share=False,
                             css_paths=os.path.join(os.path.dirname(__file__),'styles.css'),
                             head='''<script>
(function () {
  function forceLight() {
    for (const element of [document.documentElement, document.body, document.querySelector('.gradio-container')]) {
      if (element && element.classList.contains('dark')) element.classList.remove('dark');
    }
  }
  new MutationObserver(forceLight).observe(document.documentElement, {subtree:true, attributes:true, attributeFilter:['class'], childList:true});
  forceLight();
})();
</script>''',
                             allowed_paths=[os.path.abspath(os.path.join(os.path.dirname(__file__), '..', 'config', 'pku-logo.png'))])
