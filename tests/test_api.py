import time
from fastapi.testclient import TestClient
from app.main import create_app
from app.services.container import Services
from app.core.errors import ServiceError
from app.services.tasks import TaskManager

def test_api_auth_validation_batch_exact_and_tasks(settings,repo,excel):
    s=Services(settings)
    s.vectors.search=lambda *args:[]
    s.vectors.status=lambda *args:{'status':'missing'}
    with TestClient(create_app(settings,s)) as client:
        assert client.get('/api/v1/health').json()['status']=='ok'
        assert client.get('/api/v1/data/statistics').status_code==401
        headers={'X-API-Key':'user'}
        assert client.get('/api/v1/data/statistics',headers=headers).status_code==200
        exact=client.get('/icdcoding/procedure/00.0100x001',headers=headers).json()
        assert exact['mapping']['insurance']['code']=='00.0100'
        assert client.post('/icdcoding/recommend',json={'text':'','top_k':99},headers=headers).status_code==422
        r=client.post('/icdcoding/recommend',json={'text':'2型糖尿病','enable_llm':False,'enable_rerank':False},headers=headers)
        assert r.status_code==200
        assert r.json()['results'][0]['recommendation']['status']=='recommended'
        assert 'candidates' not in r.json()['results'][0]
        assert r.json()['results'][0]['source_texts'] == ['2型糖尿病']
        assert r.json()['results'][0]['insurance']['options'] == [{'code': 'E11.900', 'name': r.json()['results'][0]['insurance']['name']}]
        assert r.json()['results'][0]['insurance']['mapping_status']=='mapped'
        assert r.headers['X-Request-ID']==r.json()['request_id']
        details=client.post('/icdcoding/recommend',headers=headers,json={
            'text':'2型糖尿病','return_candidates':True,'include_retrieval':True,'include_sources':True,
        }).json()
        item=details['results'][0]
        assert item['candidates']==[]
        assert item['retrieval_queries']==['2型糖尿病'] and item['sources']
        assert details['counts']=={'disease':1,'procedure':0}

        debug=client.post('/icdcoding/search',json={'text':'2型糖尿病','debug':True,'enable_rerank':False},headers=headers).json()
        assert debug['timings']['request_total_ms']>=debug['processing_time_ms']
        assert debug['timings']['data_lock_wait_ms']>=0
        old=s.coding.run
        def fail_one(body,*args,**kwargs):
            if body.text=='bad': raise ServiceError('single_failure','test')
            return old(body,*args,**kwargs)
        s.coding.run=fail_one
        r=client.post('/icdcoding/batch',headers=headers,json={'items':[{'text':'bad'},{'text':'糖尿病','enable_llm':False,'enable_rerank':False}]})
        assert 'error' in r.json()['items'][0] and 'result' in r.json()['items'][1]
        assert client.post('/api/v1/data/import',json={'path':str(excel),'source_version':'test'},headers=headers).status_code==401
        admin={'X-Admin-Key':'admin'}
        assert client.post('/api/v1/data/import',json={'path':'../outside.xlsx','source_version':'test'},headers=admin).status_code==422
        r=client.post('/api/v1/data/import',json={'path':str(excel),'source_version':'test'},headers=admin)
        assert r.status_code==202
        task_id=r.json()['task_id']
        for _ in range(100):
            state=client.get('/api/v1/data/tasks/'+task_id,headers=admin).json()
            if state['status'] not in ('queued','running'): break
            time.sleep(.01)
        assert state['status']=='completed'
        assert client.get('/not-here').json()['error']['code']=='http_404'

def test_task_restart_and_exclusive_writer(repo):
    import threading
    repo.save_task('old','rebuild','running')
    manager=TaskManager(repo)
    assert repo.task('old')['status']=='interrupted'
    gate=threading.Event()
    manager.submit('test',lambda:gate.wait(5))
    import pytest
    with pytest.raises(ServiceError) as e: manager.submit('other',lambda:None)
    assert e.value.status==409
    gate.set();manager.close()
