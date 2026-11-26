import pytest
from app.repositories.milvus import MilvusRepository
from app.core.errors import ServiceError
from app.services.retrieval import RetrievalService

class Embedding:
    def encode(self,texts): return [[1.,0.] if '糖尿病' in t else [0.,1.] for t in texts]

class MemoryMilvus:
    def __init__(self): self.data={};self.dim={}
    def has_collection(self,name): return name in self.data
    def prepare_index_params(self):
        class Params:
            def add_index(self,**kwargs): pass
        return Params()
    def load_collection(self,**kwargs): pass
    def create_collection(self,collection_name,dimension,**kwargs): self.data[collection_name]={};self.dim[collection_name]=dimension
    def upsert(self,collection_name,data): self.data[collection_name].update({r['id']:r for r in data})
    def get(self,collection_name,ids,**kwargs): return [self.data[collection_name][i] for i in ids if i in self.data[collection_name]]
    def flush(self,**kwargs): pass
    def query(self,collection_name,**kwargs): return [{'count(*)':len(self.data[collection_name])}]
    def describe_collection(self,name): return {'fields':[{'name':'embedding','params':{'dim':self.dim[name]}}]}
    def drop_collection(self,name): del self.data[name]
    def search(self,collection_name,data,limit,**kwargs):
        rows=sorted(self.data[collection_name].values(),key=lambda r:sum(a*b for a,b in zip(r['embedding'],data[0])),reverse=True)[:limit]
        return [[{'entity':{'source_record_id':r['id']},'distance':sum(a*b for a,b in zip(r['embedding'],data[0]))} for r in rows]]

def test_build_vector_search_reuse_schema_stale(settings,repo):
    settings.embedding.dimension=2
    vectors=MilvusRepository(settings,repo,Embedding());vectors.client=MemoryMilvus()
    m=vectors.build('disease','test')
    assert m['count']==4 and m['dimension']==2
    assert vectors.build('disease','test')['skipped']
    hits=vectors.search('糖尿病','disease','test',3)
    assert hits[0]['clinical_code']=='E11.900x001'
    vectors.client.dim[m['collection']]=3
    with pytest.raises(ServiceError,match='Schema'): vectors.search('糖尿病','disease','test',3)
    vectors.client.dim[m['collection']]=2
    settings.embedding.model='changed'
    with pytest.raises(ServiceError) as e: vectors.search('糖尿病','disease','test',3)
    assert e.value.code=='index_stale'

def test_failed_rebuild_keeps_published_generation(settings,repo):
    settings.embedding.dimension=2
    v=MilvusRepository(settings,repo,Embedding());v.client=MemoryMilvus()
    old=v.build('disease','test')
    v.embedding.encode=lambda *args: (_ for _ in ()).throw(ServiceError('timeout','test'))
    with pytest.raises(ServiceError): v.build('disease','test',False)
    assert repo.get_manifest(v.key('disease','test'))==old
    assert old['collection'] in v.client.data

def test_incremental_reuses_unchanged_vectors(settings,repo,excel):
    from openpyxl import load_workbook
    from app.services.importer import ExcelImporter
    settings.embedding.dimension=2
    v=MilvusRepository(settings,repo,Embedding());v.client=MemoryMilvus()
    old=v.build('disease','test')
    w=load_workbook(excel)
    w.worksheets[0].append(['B00.000','','新疾病','B00.000','新疾病',''])
    w.save(excel)
    ExcelImporter(repo).run(excel,'test')
    called=[]
    def encode(texts): called.extend(texts);return [[1.,0.] for _ in texts]
    v.embedding.encode=encode
    new=v.build('disease','test')
    assert new['reused_vectors']==old['count']
    assert len(called)==1 and '新疾病' in called[0]
    assert old['collection'] not in v.client.data
