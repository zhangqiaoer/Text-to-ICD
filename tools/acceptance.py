"""Offline/local acceptance, run only while the API is stopped (owns Lite file)."""
import json
import time
from pathlib import Path
from fastapi.testclient import TestClient
from app.main import create_app
from app.core.config import get_settings
from app.services.container import Services

def main():
    settings=get_settings()
    source=next(settings.path(settings.data['import_root']).glob('*.xlsx'))
    services=Services(settings)
    output=settings.path('logs/acceptance.json')
    output.parent.mkdir(parents=True,exist_ok=True)
    report={'models':{},'indexes':{},'api_cases':[]}
    # No real patient data is used; results contain catalog-only test phrases.
    with TestClient(create_app(settings,services)) as client:
        print('Importing workbook',flush=True)
        report['import']=services.import_excel(source,settings.data['source_version'],'incremental')
        assert report['import']['committed']
        for kind in ('disease','procedure'):
            print('Building '+kind,flush=True)
            start=time.perf_counter()
            report['indexes'][kind]=services.vectors.build(kind,settings.data['source_version'])
            report['indexes'][kind]['seconds']=round(time.perf_counter()-start,2)
            print(kind,report['indexes'][kind],flush=True)
            output.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
        headers={'X-API-Key':settings.security['api_key']}
        report['models']=client.get('/api/v1/models/status',headers=headers).json()
        for text,kind in [('2型糖尿病伴肾脏并发症','disease'),('腹腔镜胆囊切除术','procedure'),('2型糖尿病；腹腔镜胆囊切除术','auto')]:
            r=client.post('/icdcoding/recommend',headers=headers,json={'text':text,'coding_type':kind,'enable_llm':False,'debug':True,'return_candidates':True})
            assert r.status_code==200,r.text
            data=r.json()
            assert all(x.get('candidates') for x in data['results'])
            assert all(not x['warnings'] for x in data['results']),data
            assert all(x['recommendation']['status']!='recommended' for x in data['results'])
            report['api_cases'].append(data)
            print('API case passed',text,flush=True)
        report['statistics']=client.get('/api/v1/data/statistics',headers=headers).json()
    output.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    print('Acceptance report:',output,flush=True)

if __name__=='__main__': main()
