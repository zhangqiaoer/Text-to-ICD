import threading
from app.core.locking import ReadWriteLock
from app.repositories.metadata import MetadataRepository
from app.repositories.milvus import MilvusRepository
from app.services.embedding import EmbeddingService
from app.services.reranker import RerankerService
from app.services.llm import LLMService
from app.services.llm_medical_extractor import MedicalTextExtractor
from app.services.retrieval import RetrievalService
from app.services.coding import CodingService
from app.services.tasks import TaskManager
from app.services.importer import ExcelImporter

class Services:
    def __init__(self,settings):
        self.settings=settings
        self.data_lock=ReadWriteLock()
        self.meta=MetadataRepository(settings.path(settings.data['database']))
        self.embedding=EmbeddingService(settings.embedding)
        self.reranker=RerankerService(settings.reranker)
        self.llm=LLMService(settings.llm)
        self.medical_extractor=MedicalTextExtractor(self.llm)
        self.vectors=MilvusRepository(settings,self.meta,self.embedding)
        self.retrieval=RetrievalService(settings,self.meta,self.vectors,self.reranker)
        self.coding=CodingService(settings,self.meta,self.retrieval,self.llm)
        self.tasks=TaskManager(self.meta)

    def import_excel(self,path,version,mode):
        with self.data_lock:
            result=ExcelImporter(self.meta,self.settings.data.get('missing_primary_code','reject')).run(path,version,mode)
            if result.get('committed'):
                try: result['keyword_indexes']=self.retrieval.preload(version)
                except Exception:
                    self.retrieval.invalidate(version)
                    raise
            return result

    def rebuild(self,version,kind,incremental):
        with self.data_lock:
            kinds=['disease','procedure'] if kind=='all' else [kind]
            return {k:self.vectors.build(k,version,incremental) for k in kinds}

    def close(self):
        self.tasks.close()
        self.retrieval.close()
        self.vectors.close()
        for m in (self.embedding,self.reranker,self.llm): m.close()
