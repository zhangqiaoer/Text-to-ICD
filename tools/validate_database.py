"""命令行工具：校验元数据 SQLite 与向量索引完整性及统计信息。"""

import os
import json
import httpx
from app.core.config import api_base_url

if __name__=='__main__':
    r=httpx.get(api_base_url()+'/api/v1/data/statistics',headers={'X-API-Key':os.getenv('API_KEY','')},timeout=60,trust_env=False)
    r.raise_for_status()
    data=r.json()
    print(json.dumps(data,ensure_ascii=False,indent=2))
    if any(v['status']!='ready' for v in data['indexes'].values()): raise SystemExit(1)
