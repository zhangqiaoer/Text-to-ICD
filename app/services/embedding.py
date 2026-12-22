"""文本向量化服务封装，支持远程 OpenAI 兼容接口与本地 SentenceTransformer 模型。"""

import math

from app.core.errors import ServiceError
from app.services.model_client import ModelHTTP, batched, ordered_batch_items


class EmbeddingService(ModelHTTP):
    """提供批量文本向量编码与维度/数值合法性校验。"""

    def __init__(self, config, client=None):
        """初始化向量化服务。

        Args:
            config: Embedding 配置对象。
            client: 可选的外部 httpx.Client 实例。
        """
        super().__init__(config, client)
        self.local_model = None

    def encode(self, texts):
        """将文本列表编码为归一化向量列表。

        Args:
            texts: 待编码的文本列表。

        Returns:
            与输入顺序一一对应的浮点向量列表；空输入返回空列表。

        Raises:
            ServiceError: 响应格式非法、数量/维度不匹配或存在非有限值/零向量时抛出。
        """
        if not texts:
            return []

        output = []
        for batch in batched(texts, self.config.batch_size):
            if self.config.provider == 'local':
                # 本地模型懒加载，避免未启用时产生启动开销
                if self.local_model is None:
                    from sentence_transformers import SentenceTransformer
                    self.local_model = SentenceTransformer(self.config.model)
                vectors = self.local_model.encode(batch, normalize_embeddings=True).tolist()
            else:
                data = self.post('/embeddings', {'model': self.config.model, 'input': batch})
                raw_items = data.get('data') if isinstance(data, dict) else None
                items = ordered_batch_items(
                    raw_items,
                    len(batch),
                    'invalid_embedding',
                    '向量响应数量或索引不合法',
                )
                try:
                    vectors = [x['embedding'] for x in items]
                except (KeyError, TypeError):
                    raise ServiceError('invalid_embedding', '向量响应数量或索引不合法')

            self._validate_vectors(vectors, len(batch), output)
            output.extend(vectors)
        return output

    def _validate_vectors(self, vectors, expected_len, existing_output):
        """校验单批向量的数量、维度一致性、有限数值及非零性。"""
        try:
            dimension = len(vectors[0])
            if len(vectors) != expected_len or not dimension:
                raise ValueError('batch size or empty dimension')
            if self.config.dimension and dimension != self.config.dimension:
                raise ValueError('configured dimension mismatch')
            for vec in vectors:
                if len(vec) != dimension or any(not math.isfinite(float(n)) for n in vec):
                    raise ValueError('invalid vector value')
                if not any(vec):
                    raise ValueError('zero vector')
            if existing_output and dimension != len(existing_output[0]):
                raise ValueError('cross-batch dimension mismatch')
        except (ValueError, TypeError, IndexError):
            raise ServiceError(
                'embedding_dimension_mismatch',
                '向量维度、数量或数值不合法，必须检查模型及索引配置',
            )
