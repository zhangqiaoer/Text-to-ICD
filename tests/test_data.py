from app.services.importer import ExcelImporter,cell_text
from app.services.mapping import resolve_mapping
from openpyxl import Workbook,load_workbook

def test_import_headers_counts_idempotency(repo,excel):
    report=ExcelImporter(repo).run(excel,'test')
    assert report['committed'] and report['duplicates']==1
    assert report['total']==8 and report['failed']==0
    before=repo.statistics()
    ExcelImporter(repo).run(excel,'test')
    assert repo.statistics()==before
    assert len(repo.exact('disease','E11.900x001','test')[0]['sources'])==2

def test_code_strings_and_type_version_isolation(repo):
    assert repo.exact('procedure','00.0100x001','test')
    assert not repo.exact('disease','00.0100x001','test')
    assert not repo.exact('procedure','00.0100x001','other')

def test_missing_and_conflict_mapping(repo):
    assert resolve_mapping(repo,'disease','A00.000','test')['insurance']['mapping_status']=='missing'
    conflict=resolve_mapping(repo,'disease','C00.000','test')
    assert conflict['conflict'] and conflict['clinical'] is None
    assert conflict['insurance']['mapping_status']=='conflict'
    assert len(conflict['variants'])==2

def test_version_mapping_never_insurance(repo):
    assert repo.convert_version('disease','E11.9','test','2.0')[0]['target_code']=='E11.900x001'
    assert not repo.exact('disease','E11.9','test')
    assert resolve_mapping(repo,'disease','E11.900x001','test')['insurance']['code']=='E11.900'

def test_numeric_format_preservation():
    s=Workbook().active
    s['A1']=0.01;s['A1'].number_format='00.0000'
    assert cell_text(s['A1'])=='00.0100'
    s['A2']=1.2
    import pytest
    with pytest.raises(ValueError): cell_text(s['A2'])

def test_failed_import_atomic(repo,excel):
    old=repo.statistics()
    w=load_workbook(excel);w.worksheets[0]['A4']=1.1;w.save(excel)
    report=ExcelImporter(repo).run(excel,'test','replace')
    assert not report['committed'] and report['failed']==1
    assert repo.statistics()==old

def test_replace_removes_old_rows(repo,excel):
    w=load_workbook(excel);w.worksheets[0].delete_rows(6,1);w.save(excel)
    ExcelImporter(repo).run(excel,'test','replace')
    assert not repo.exact('disease','A00.000','test')
