"""命令行/测试辅助客户端：封装对编码 API 服务的 HTTP 调用。"""

import os
import time
import httpx
from app.core.config import api_base_url

def submit(path,body,base=None):
    base=(base or api_base_url()).rstrip('/')
    with httpx.Client(timeout=60,trust_env=False,headers={'X-Admin-Key':os.getenv('ADMIN_API_KEY','')}) as client:
        r=client.post(base+'/api/v1/data/'+path,json=body)
        if r.status_code==404:
            raise SystemExit(f'{base} 没有本工程的管理接口。请确认已启动 start_api.ps1，并检查 config/config.yaml 的 api.port 与 API_BASE_URL。')
        r.raise_for_status()
        task=r.json()
        print(task,flush=True)
        while True:
            r=client.get(base+'/api/v1/data/tasks/'+task['task_id'])
            r.raise_for_status()
            state=r.json()
            if state['status'] not in ('queued','running'):
                print(__import__('json').dumps(state,ensure_ascii=False,indent=2))
                if state['status']!='completed': raise SystemExit(1)
                return state
            time.sleep(2)
