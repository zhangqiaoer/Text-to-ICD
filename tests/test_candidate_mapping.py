import pytest
from app.models.schemas import CodingRequest
from app.services.coding import CodingService
from app.services.retrieval import RetrievalService
from tests.test_retrieval import Reranker,LLM

def service(settings,repo):
    class Vector:
        def search(self,*args): return []
    return CodingService(settings,repo,RetrievalService(settings,repo,Vector(),Reranker()),LLM())

@pytest.mark.parametrize('debug',[False,True])
@pytest.mark.parametrize('search_only',[False,True])
def test_no_llm_candidates_show_database_mapping_without_selection(settings,repo,debug,search_only):
    response=service(settings,repo).run(CodingRequest(text='诊断为2型糖尿病；已行腹腔镜胆囊切除术',enable_llm=False,debug=debug),search_only=search_only)
    disease,procedure=response['results']
    assert disease['candidates'][0]['insurance']=={'code':'E11.900','name':'2型糖尿病','mapping_status':'mapped'}
    assert procedure['candidates'][0]['insurance']['code']=='00.0100'
    assert disease['candidates'][0]['mapping_sources'][0]['row_number']==4
    assert all(r['clinical'] is None and r['insurance']['mapping_status']=='not_selected' for r in response['results'])
    assert all(r['recommendation']['status']=='need_review' for r in response['results'])

def test_candidate_missing_and_conflicting_mapping(settings,repo):
    coding=service(settings,repo)
    response=coding.run(CodingRequest(text='A00.000；C00.000',enable_llm=False))
    missing,conflict=[r['candidates'][0] for r in response['results']]
    assert missing['insurance']=={'code':None,'name':None,'mapping_status':'missing'}
    assert conflict['insurance']=={'code':None,'name':None,'mapping_status':'conflict'}
    assert conflict['clinical_conflict']
    assert {r['insurance_code'] for r in conflict['mapping_variants']}=={'C00.000','C00.001'}
    assert len(conflict['mapping_sources'])==1
    assert sum(len(v['sources']) for v in conflict['mapping_variants'])==2

def test_candidate_mapping_isolated_by_version(settings,repo,excel):
    from openpyxl import load_workbook
    from app.services.importer import ExcelImporter
    w=load_workbook(excel)
    for n in (4,5): w.worksheets[0].cell(n,4,'E11.999')
    w.save(excel)
    ExcelImporter(repo).run(excel,'other')
    coding=service(settings,repo)
    for version,insurance in [('test','E11.900'),('other','E11.999')]:
        result=coding.run(CodingRequest(text='2型糖尿病',enable_llm=False,source_version=version))
        assert result['results'][0]['candidates'][0]['insurance']['code']==insurance

def test_candidates_can_be_omitted(settings,repo):
    result=service(settings,repo).run(CodingRequest(text='2型糖尿病',enable_llm=False,return_candidates=False))
    assert 'candidates' not in result['results'][0]
