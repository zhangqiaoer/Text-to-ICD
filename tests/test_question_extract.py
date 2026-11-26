from fastapi.testclient import TestClient
from app.main import create_app
from app.services.container import Services
from app.services.llm_medical_extractor import MedicalExtraction


def test_question_term_maps_without_intent(settings,repo):
    service=Services(settings)
    class Fake:
        def extract(self,text,max_targets):return MedicalExtraction(disease=['2型糖尿病'],operation=[])
    service.medical_extractor=Fake()
    with TestClient(create_app(settings,service)) as client:
        response=client.post('/api/v1/coding/recommend-extracted',headers={'X-API-Key':'user'},json={'text':'2型糖尿病是什么？','enable_llm':False})
        assert response.status_code==200,response.text
        data=response.json();result=data['results'][0]
        assert data['extraction']=={'disease':['2型糖尿病'],'operation':[]}
        assert result['clinical']['code']=='E11.900x001' and result['insurance']['code']=='E11.900'


def test_no_terms_is_explicit_and_does_not_call_coding(settings,repo,monkeypatch):
    service=Services(settings)
    class Fake:
        def extract(self,*args):return MedicalExtraction(disease=[],operation=[])
    service.medical_extractor=Fake()
    monkeypatch.setattr(service.coding,'run',lambda *a,**k:(_ for _ in ()).throw(AssertionError('coding should not run')))
    with TestClient(create_app(settings,service)) as client:
        data=client.post('/api/v1/coding/recommend-extracted',headers={'X-API-Key':'user'},json={'text':'你好'}).json()
        assert data['status']=='needs_input' and data['results']==[]
        assert data['warnings'][0]['code']=='no_extracted_targets'


def test_negated_term_reaches_mapping_without_status_review(settings,repo):
    service=Services(settings)
    class Fake:
        def extract(self,text,max_targets):
            return MedicalExtraction(disease=['2型糖尿病'],operation=[])
    service.medical_extractor=Fake()
    with TestClient(create_app(settings,service)) as client:
        response=client.post('/api/v1/coding/recommend-extracted',headers={'X-API-Key':'user'},
                             json={'text':'否认2型糖尿病','enable_llm':False})
        assert response.status_code==200,response.text
        result=response.json()['results'][0]
        assert result['clinical']['code']=='E11.900x001'
        assert result['recommendation']['status']=='recommended'
        assert '输入含否定' not in result['recommendation']['reason']


def test_empty_extraction_single_sentence_exact_fallback(settings,repo,monkeypatch):
    service=Services(settings)
    class Fake:
        def extract(self,*args): return MedicalExtraction(disease=[],operation=[])
    service.medical_extractor=Fake()
    monkeypatch.setattr(service.retrieval,'search',lambda *a,**k:(_ for _ in ()).throw(AssertionError('must not use fuzzy search')))
    with TestClient(create_app(settings,service)) as client:
        response=client.post('/api/v1/coding/recommend-extracted',headers={'X-API-Key':'user'},
                             json={'text':' ２型糖尿病。','enable_llm':True,'debug':True})
        assert response.status_code==200,response.text
        data=response.json()
        assert data['extraction']=={'disease':[],'operation':[]}
        assert data['extraction_fallback']['method']=='single_sentence_exact'
        assert data['results'][0]['clinical']['code']=='E11.900x001'
        assert data['results'][0]['insurance']['code']=='E11.900'
        assert data['results'][0]['match_method']=='exact_name'
        assert data['timings']['data_lock_wait_ms']>=0

def test_empty_extraction_multisentence_or_ambiguous_does_not_fallback(settings,repo,monkeypatch):
    service=Services(settings)
    class Fake:
        def extract(self,*args):return MedicalExtraction(disease=[],operation=[])
    service.medical_extractor=Fake()
    monkeypatch.setattr(service.coding,'run',lambda *a,**k:(_ for _ in ()).throw(AssertionError('coding should not run')))
    with TestClient(create_app(settings,service)) as client:
        for text in ('2型糖尿病；高血压', '唇癌'):
            data=client.post('/api/v1/coding/recommend-extracted',headers={'X-API-Key':'user'},
                             json={'text':text}).json()
            assert data['status']=='needs_input'
            assert data['results']==[] and 'extraction_fallback' not in data
