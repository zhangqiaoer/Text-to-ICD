from app.services.model_client import ModelHTTP, finite_score
from app.core.errors import ServiceError

class RerankerService(ModelHTTP):
    def __init__(self, config, client=None):
        super().__init__(config, client)
        self.local_model = None

    def rank(self, query, candidates):
        scored = []
        for start in range(0, len(candidates), self.config.batch_size):
            batch = candidates[start:start+self.config.batch_size]
            docs = [x['searchable_text'] for x in batch]
            try:
                if self.config.provider == 'local':
                    if self.local_model is None:
                        from sentence_transformers import CrossEncoder
                        self.local_model = CrossEncoder(self.config.model)
                    scores = [finite_score(s) for s in self.local_model.predict([(query,d) for d in docs])]
                else:
                    data = self.post('', {'model':self.config.model, 'query':query, 'documents':docs})
                    items = sorted(data['results'], key=lambda x:x['index'])
                    if [x['index'] for x in items] != list(range(len(batch))): raise ValueError()
                    scores = [finite_score(x['relevance_score']) for x in items]
                if len(scores) != len(batch): raise ValueError()
            except (ValueError, KeyError, TypeError):
                raise ServiceError('invalid_rerank_response', '重排序响应不完整或分数不合法')
            scored.extend([{**c,'reranker_score':s} for c,s in zip(batch,scores)])
        return sorted(scored,key=lambda x:x['reranker_score'],reverse=True)
