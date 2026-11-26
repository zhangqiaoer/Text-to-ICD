from pathlib import Path
import pytest
from openpyxl import Workbook
from app.core.config import get_settings
from app.repositories.metadata import MetadataRepository
from app.services.importer import ExcelImporter

@pytest.fixture
def settings(tmp_path):
    c=get_settings().model_copy(deep=True)
    c.data.update(database=str(tmp_path/'meta.db'),import_root=str(tmp_path),source_version='test')
    c.milvus['local_path']=str(tmp_path/'vectors.db')
    c.logging['directory']=str(tmp_path/'logs')
    c.security={'api_key':'user','admin_key':'admin'}
    c.llm.request_logging.enabled=False
    c.llm.request_logging.path=str(tmp_path/'llm.jsonl')
    for m in (c.embedding,c.reranker,c.llm): m.max_retries=0
    return c

@pytest.fixture
def excel(tmp_path):
    w=Workbook();w.remove(w.active)
    for kind,title,code_name,name_name in [('disease','湖北2.0版疾病完整库（含医保映射）','诊断编码','诊断名称'),('procedure','湖北2.0版手术完整库（含医保映射）','手术编码','手术名称')]:
        s=w.create_sheet(title)
        s.append(['说明标题']);s.append([])
        s.append([code_name,'附加码',name_name,'医保对应码','医保对应名称','备注'])
        if kind=='disease':
            s.append(['E11.900x001','','2型糖尿病','E11.900','2型糖尿病',''])
            s.append(['E11.900x001','','2型糖尿病','E11.900','2型糖尿病',''])
            s.append(['A00.000','','霍乱',None,None,''])
            s.append(['C00.000','','唇癌','C00.000','唇癌',''])
            s.append(['C00.000','','唇癌','C00.001','另一医保名称',''])
        else: s.append(['00.0100x001','','腹腔镜胆囊切除术','00.0100','胆囊切除术',''])
    s=w.create_sheet('疾病新增编码对应2.0映射')
    s.append(['说明']);s.append(['诊断码','诊断名','2.0疾病编码','2.0疾病名称'])
    s.append(['E11.9','糖尿病','E11.900x001','2型糖尿病'])
    s=w.create_sheet('手术新增编码对应3.0映射')
    s.append(['操作码','附加码','操作名','3.0编码','3.0名称'])
    s.append(['00.1','','新术式','00.0100x001','旧术式'])
    path=tmp_path/'fixture.xlsx';w.save(path)
    return path

@pytest.fixture
def repo(settings,excel):
    r=MetadataRepository(settings.path(settings.data['database']))
    ExcelImporter(r).run(excel,'test')
    return r
