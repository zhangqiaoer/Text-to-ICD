"""Benchmark catalog-only examples against an isolated data copy, never the live Lite file."""
import argparse
import json
import os
import shutil
import socket
import sqlite3
import tempfile
import time
from pathlib import Path
from fastapi.testclient import TestClient
from app.core.config import ROOT,get_settings
from app.main import create_app
from app.services.container import Services

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--llm',action='store_true',help='also call the configured LLM with a catalog-only example')
    parser.add_argument('--ui',action='store_true',help='also verify the actual Gradio HTTP callback')
    parser.add_argument('--output',default='logs/timing-benchmark-optimized.json')
    args=parser.parse_args()
    original=get_settings()
    if original.milvus['mode']!='local': raise SystemExit('This isolated benchmark requires Milvus local mode.')
    scratch=ROOT/'.test_tmp';scratch.mkdir(exist_ok=True)
    directory=Path(tempfile.mkdtemp(prefix='timing-benchmark-',dir=scratch))
    settings=original.model_copy(deep=True)
    settings.data['database']=str(directory/'metadata.db')
    settings.milvus['local_path']=str(directory/'vectors.db')
    # A consistent SQLite backup avoids copying an active WAL database incorrectly.
    with sqlite3.connect(original.path(original.data['database']).as_uri()+'?mode=ro',uri=True) as src:
        if src.execute("SELECT COUNT(*) FROM tasks WHERE status IN ('queued','running')").fetchone()[0]:
            raise SystemExit('Wait for import/rebuild tasks to finish before taking a benchmark copy.')
        with sqlite3.connect(settings.data['database']) as dst: src.backup(dst)
    source=original.path(original.milvus['local_path'])
    if source.is_dir(): shutil.copytree(source,settings.milvus['local_path'])
    else: shutil.copy2(source,settings.milvus['local_path'])
    start=time.perf_counter()
    services=Services(settings)
    llm_requests=[]
    services.llm.client.event_hooks['request'].append(lambda request:llm_requests.append(1))
    report={'source':'isolated copy of the local catalog and vectors','llm_requested':args.llm,
            'startup_ms':round((time.perf_counter()-start)*1000,3),'cases':[]}
    with TestClient(create_app(settings,services)) as client:
        headers={'X-API-Key':settings.security['api_key']}
        cases=[('disease_cold','2型糖尿病','disease',False),('disease_warm','2型糖尿病','disease',False),
               ('procedure_cold','腹腔镜胆囊切除术','procedure',False),('procedure_warm','腹腔镜胆囊切除术','procedure',False),
               ('mixed_warm','2型糖尿病；腹腔镜胆囊切除术','auto',False)]
        if args.llm: cases.append(('llm_mixed_warm','2型糖尿病，腹腔镜胆囊切除术','auto',True))
        for name,text,kind,llm in cases:
            before_llm=len(llm_requests)
            response=client.post('/api/v1/coding/recommend',headers=headers,json={
                'text':text,'coding_type':kind,'enable_llm':llm,'enable_rerank':True,'debug':True})
            response.raise_for_status()
            data=response.json()
            report['cases'].append({'name':name,'status':data['status'],'processing_time_ms':data['processing_time_ms'],
                                    'llm_http_requests':len(llm_requests)-before_llm,
                                    'result_count':len(data['results']),
                                    'clinical_codes':[r['clinical']['code'] if r['clinical'] else None for r in data['results']],
                                    'insurance_codes':[r['insurance']['code'] for r in data['results']],
                                    'recommendation_statuses':[r['recommendation']['status'] for r in data['results']],
                                    'timings':data['timings'],'warnings':data['warnings'],
                                    'retrievals':data.get('retrievals',[]),
                                    'targets':[{'coding_type':r['coding_type'],'timings':r['timings'],'warnings':r['warnings']} for r in data['results']]})
            print(name,data['status'],data['processing_time_ms'],'ms',flush=True)
        if args.ui:
            os.environ['GRADIO_ANALYTICS_ENABLED']='False'
            import frontend.gradio_app as ui
            from gradio_client import Client
            def call_api(method,path,body=None,key=''):
                r=client.request(method,path,json=body,headers=headers)
                r.raise_for_status()
                return r.json()
            ui.api=call_api
            with socket.socket() as sock:
                sock.bind(('127.0.0.1',0));port=sock.getsockname()[1]
            demo=ui.build_ui()
            try:
                demo.queue().launch(server_name='127.0.0.1',server_port=port,share=False,prevent_thread_lock=True,quiet=True)
                outputs=Client(f'http://127.0.0.1:{port}',verbose=False).predict('2型糖尿病','disease',5,True,False,'',api_name='/recommend')
                assert len(outputs)==6 and outputs[3] and '耗时' in outputs[4]
                assert 'keyword_exact_matching_ms' in outputs[-1]['retrievals'][0]['timings']
                report['gradio_timing_callback']='passed'
                print('Gradio timing table and analysis callback passed',flush=True)
            finally: demo.close()
    output=original.path(args.output)
    output.parent.mkdir(exist_ok=True)
    output.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    print('Report:',output,flush=True)

if __name__=='__main__': main()
