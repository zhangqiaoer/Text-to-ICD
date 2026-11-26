"""Run after building indexes, with API/UI stopped; starts and closes owned processes."""
import json
import os
import socket
import subprocess
import sys
import time
from pathlib import Path
import httpx
from app.core.config import ROOT

def free_port():
    with socket.socket() as sock:
        sock.bind(('127.0.0.1',0))
        return sock.getsockname()[1]

def main():
    api_port,ui_port=free_port(),free_port()
    env={**os.environ,'API_PORT':str(api_port),'API_HOST':'127.0.0.1',
         'GRADIO_ANALYTICS_ENABLED':'False','API_BASE_URL':f'http://127.0.0.1:{api_port}'}
    logdir=ROOT/'logs';logdir.mkdir(exist_ok=True)
    with (logdir/'smoke-server.log').open('w',encoding='utf-8') as log:
        process=subprocess.Popen([sys.executable,'-m','tools.run_api'],cwd=ROOT,env=env,stdout=log,stderr=log,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name=='nt' else 0)
        demo=None
        try:
            base=env['API_BASE_URL']
            for _ in range(100):
                if process.poll() is not None: raise RuntimeError('API startup failed; see logs/smoke-server.log')
                try:
                    if httpx.get(base+'/api/v1/health',timeout=1,trust_env=False).status_code==200: break
                except httpx.RequestError: pass
                time.sleep(.2)
            else: raise RuntimeError('API startup timeout')
            os.environ['API_BASE_URL']=base
            os.environ['GRADIO_ANALYTICS_ENABLED']='False'
            from frontend.gradio_app import build_ui
            demo=build_ui()
            demo.launch(server_name='127.0.0.1',server_port=ui_port,share=False,prevent_thread_lock=True,quiet=True)
            assert httpx.get(f'http://127.0.0.1:{ui_port}',trust_env=False).status_code==200
            from gradio_client import Client
            client=Client(f'http://127.0.0.1:{ui_port}',verbose=False)
            result=client.predict('腹腔镜胆囊切除术','procedure',5,True,False,os.getenv('API_KEY',''),api_name='/recommend')
            detail=result[-1]
            assert detail['results'][0]['candidates']
            assert detail['status']=='success',detail
            summary={'api_health':'ok','gradio_http':200,'gradio_callback':'passed',
                     'candidate_count':len(detail['results'][0]['candidates']),
                     'first_candidate':detail['results'][0]['candidates'][0]['clinical_code'],
                     'processing_time_ms':detail['processing_time_ms']}
            (logdir/'ui-smoke.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2),encoding='utf-8')
            print(json.dumps(summary,ensure_ascii=False),flush=True)
        finally:
            if demo is not None: demo.close()
            process.terminate()
            try: process.wait(timeout=20)
            except subprocess.TimeoutExpired: process.kill();process.wait()

if __name__=='__main__': main()
