import math
from app.services.model_client import ModelHTTP
from app.core.errors import ServiceError

class EmbeddingService(ModelHTTP):
    def __init__(self, config, client=None):
        super().__init__(config, client)
        self.local_model = None

    def encode(self, texts):
        if not texts: return []
        output = []
        for start in range(0, len(texts), self.config.batch_size):
            batch = texts[start:start+self.config.batch_size]
            if self.config.provider == 'local':
                if self.local_model is None:
                    from sentence_transformers import SentenceTransformer
                    self.local_model = SentenceTransformer(self.config.model)
                vectors = self.local_model.encode(batch, normalize_embeddings=True).tolist()
            else:
                data = self.post('/embeddings', {'model': self.config.model, 'input':batch})
                try:
                    items = sorted(data['data'], key=lambda x: x['index'])
                    if [x['index'] for x in items] != list(range(len(batch))): raise ValueError()
                    vectors = [x['embedding'] for x in items]
                except (KeyError, TypeError, ValueError):
                    raise ServiceError('invalid_embedding', '向量响应数量或索引不合法')
            try:
                dimension = len(vectors[0])
                if len(vectors) != len(batch) or not dimension: raise ValueError()
                if self.config.dimension and dimension != self.config.dimension: raise ValueError()
                for v in vectors:
                    if len(v) != dimension or any(not math.isfinite(float(n)) for n in v): raise ValueError()
                    if not any(v): raise ValueError()
                if output and dimension != len(output[0]): raise ValueError()
            except (ValueError, TypeError, IndexError):
                raise ServiceError('embedding_dimension_mismatch', '向量维度、数量或数值不合法，必须检查模型及索引配置')
            output.extend(vectors)
        return output
