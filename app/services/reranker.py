"""候选重排序（Rerank）服务封装，支持远程 HTTP 接口与本地 CrossEncoder 模型。"""

from app.core.errors import ServiceError
from app.services.model_client import ModelHTTP, batched, finite_score, ordered_batch_items


class RerankerService(ModelHTTP):
    """对召回的候选记录按相关性得分降序重排。"""

    def __init__(self, config, client=None):
        """初始化重排序服务。

        Args:
            config: Reranker 配置对象。
            client: 可选的外部 httpx.Client 实例。
        """
        super().__init__(config, client)
        self.local_model = None

    def rank(self, query, candidates):
        """计算查询文本与候选记录的相关性得分并降序排列。

        Args:
            query: 用户原始查询文本。
            candidates: 候选记录列表，每项须包含 'searchable_text' 字段。

        Returns:
            附加了 'reranker_score' 字段并按分数降序排列的新候选列表。

        Raises:
            ServiceError: 响应不完整或分数非有限数值时抛出。
        """
        scored = []
        for batch in batched(candidates, self.config.batch_size):
            docs = [x['searchable_text'] for x in batch]
            try:
                if self.config.provider == 'local':
                    # 本地 CrossEncoder 懒加载
                    if self.local_model is None:
                        from sentence_transformers import CrossEncoder
                        self.local_model = CrossEncoder(self.config.model)
                    raw_scores = self.local_model.predict([(query, d) for d in docs])
                    scores = [finite_score(s) for s in raw_scores]
                else:
                    data = self.post('', {'model': self.config.model, 'query': query, 'documents': docs})
                    raw_items = data.get('results') if isinstance(data, dict) else None
                    items = ordered_batch_items(
                        raw_items,
                        len(batch),
                        'invalid_rerank_response',
                        '重排序响应不完整或分数不合法',
                    )
                    scores = [finite_score(x['relevance_score']) for x in items]
                if len(scores) != len(batch):
                    raise ValueError('score count mismatch')
            except ServiceError:
                raise
            except (ValueError, KeyError, TypeError):
                raise ServiceError('invalid_rerank_response', '重排序响应不完整或分数不合法')
            scored.extend([{**c, 'reranker_score': s} for c, s in zip(batch, scores)])
        return sorted(scored, key=lambda x: x['reranker_score'], reverse=True)
