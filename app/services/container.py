"""服务依赖容器（DI Container）：统一装配仓储、模型客户端、检索、编码与任务管理组件。"""

from app.core.locking import ReadWriteLock
from app.repositories.metadata import MetadataRepository
from app.repositories.milvus import MilvusRepository
from app.services.coding import CodingService
from app.services.embedding import EmbeddingService
from app.services.importer import ExcelImporter
from app.services.llm import LLMService
from app.services.llm_medical_extractor import MedicalTextExtractor
from app.services.reranker import RerankerService
from app.services.retrieval import RetrievalService
from app.services.tasks import TaskManager


class Services:
    """应用级单例依赖容器，管理所有核心组件生命周期与数据读写锁。"""

    def __init__(self, settings):
        """根据配置初始化全部仓储与业务服务。

        Args:
            settings: 应用全局配置对象。
        """
        self.settings = settings
        self.data_lock = ReadWriteLock()
        self.meta = MetadataRepository(settings.path(settings.data['database']))
        self.embedding = EmbeddingService(settings.embedding)
        self.reranker = RerankerService(settings.reranker)
        self.llm = LLMService(settings.llm)
        # 保留术语抽取服务备用
        self.medical_extractor = MedicalTextExtractor(self.llm)
        self.vectors = MilvusRepository(settings, self.meta, self.embedding)
        self.retrieval = RetrievalService(settings, self.meta, self.vectors, self.reranker)
        self.coding = CodingService(settings, self.meta, self.retrieval, self.llm)
        self.tasks = TaskManager(self.meta)

    def import_excel(self, path, version, mode):
        """在写锁保护下导入 Excel 编码表并预热对应版本的关键词索引。

        Args:
            path: Excel 文件路径。
            version: 目标数据版本号。
            mode: 导入模式（incremental / replace）。

        Returns:
            导入结果报告字典。
        """
        with self.data_lock:
            missing_policy = self.settings.data.get('missing_primary_code', 'reject')
            result = ExcelImporter(self.meta, missing_policy).run(path, version, mode)
            if result.get('committed'):
                try:
                    result['keyword_indexes'] = self.retrieval.preload(version)
                except Exception:
                    # 预热失败时清空该版本缓存，防止使用旧索引快照
                    self.retrieval.invalidate(version)
                    raise
            return result

    def rebuild(self, version, kind, incremental):
        """在写锁保护下重建指定类型与版本的向量索引。

        Args:
            version: 数据版本号。
            kind: 编码类型（disease / procedure / all）。
            incremental: 是否增量构建。

        Returns:
            各类型的构建结果字典。
        """
        with self.data_lock:
            kinds = ['disease', 'procedure'] if kind == 'all' else [kind]
            return {k: self.vectors.build(k, version, incremental) for k in kinds}

    def close(self):
        """按依赖逆序释放线程池、索引、连接与 HTTP 模型客户端资源。"""
        self.tasks.close()
        self.retrieval.close()
        self.vectors.close()
        for client in (self.embedding, self.reranker, self.llm):
            client.close()
