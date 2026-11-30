"""One reusable connection per API process. UI accesses it only through the API."""
import json
import threading
import uuid
from app.core.errors import ServiceError
from app.repositories.metadata import digest

def clinical_text(r):
    return r['clinical_name']

class MilvusRepository:
    def __init__(self, settings, metadata, embedding):
        self.settings, self.meta, self.embedding = settings, metadata, embedding
        self.client = None
        self.loaded = set()
        self.lock = threading.RLock()

    def connect(self):
        if self.client is None:
            try:
                from pymilvus import MilvusClient
                config = self.settings.milvus
                if config['mode']=='local':
                    path = self.settings.path(config['local_path'])
                    path.parent.mkdir(parents=True, exist_ok=True)
                    self.client = MilvusClient(uri=str(path))
                else:
                    self.client = MilvusClient(**config['remote'])
            except Exception:
                raise ServiceError('milvus_unavailable','Milvus 连接失败；Windows 可通过 Docker 运行 Lite 或连接远程 Milvus')
        return self.client

    def model_signature(self):
        c = self.settings.embedding
        identity=[c.provider,c.base_url,c.model,c.dimension,self.settings.milvus['metric_type'],'clinical_name_only_v1']
        if c.revision: identity.append(c.revision)
        return digest(identity)

    def key(self, kind, version): return f'vector:{kind}:{version}'

    def ensure_loaded(self,client,name):
        if name not in self.loaded:
            client.load_collection(collection_name=name)
            self.loaded.add(name)

    def build(self, kind, version, incremental=True):
        with self.lock:
            rows = self.meta.all(kind,version)
            if not rows: raise ServiceError('empty_dataset', '该类型及版本没有数据',422)
            fingerprint = digest([r['id'] for r in rows])
            old = self.meta.get_manifest(self.key(kind,version))
            client = self.connect()
            if incremental and old and old['fingerprint']==fingerprint and old['model']==self.model_signature() and client.has_collection(old['collection']):
                self.check_dimension(client,old)
                self.ensure_loaded(client,old['collection'])
                return {**old,'skipped':True}
            # Publish only after the new generation is complete. Failures leave old generation intact.
            name = self.settings.milvus['collection_prefix'] + '_' + kind + '_' + uuid.uuid4().hex[:12]
            dimension = None
            reuse=bool(incremental and old and old['model']==self.model_signature() and client.has_collection(old['collection']))
            if reuse: self.ensure_loaded(client,old['collection'])
            reused=0
            try:
                for start in range(0,len(rows),self.settings.embedding.batch_size):
                    batch = rows[start:start+self.settings.embedding.batch_size]
                    cached={}
                    if reuse:
                        cached={r['id']:r['embedding'] for r in client.get(collection_name=old['collection'],ids=[r['id'] for r in batch],output_fields=['embedding'])}
                    missing=[r for r in batch if r['id'] not in cached]
                    encoded=self.embedding.encode([clinical_text(r) for r in missing])
                    cached.update({r['id']:v for r,v in zip(missing,encoded)})
                    vectors=[cached[r['id']] for r in batch]
                    reused+=len(batch)-len(missing)
                    if dimension is None:
                        dimension = len(vectors[0])
                        index_params=client.prepare_index_params()
                        index_params.add_index(field_name='embedding',index_type='FLAT',metric_type=self.settings.milvus['metric_type'])
                        client.create_collection(collection_name=name,dimension=dimension,primary_field_name='id',
                                                 id_type='string',max_length=64,vector_field_name='embedding',
                                                 metric_type=self.settings.milvus['metric_type'],auto_id=False,
                                                 consistency_level='Strong',index_params=index_params)
                    if any(len(v)!=dimension for v in vectors): raise ServiceError('embedding_dimension_mismatch','构建期间向量维度变化')
                    payload = [{**{k:r[k] for k in ('id','coding_type','clinical_code','clinical_name','source_version')},
                                'source_record_id':r['id'],'searchable_text':clinical_text(r),'embedding':v} for r,v in zip(batch,vectors)]
                    client.upsert(collection_name=name,data=payload)
                client.flush(collection_name=name)
                self.ensure_loaded(client,name)
                count = int(client.query(collection_name=name,filter='',output_fields=['count(*)'])[0]['count(*)'])
                if count != len(rows): raise ServiceError('vector_count_mismatch','向量与结构化记录数量不一致')
                if self.meta.fingerprint(kind,version)!=fingerprint: raise ServiceError('dataset_changed','构建期间数据已变化，请重新构建')
                manifest = {'collection':name,'fingerprint':fingerprint,'model':self.model_signature(),'dimension':dimension,'count':count,'reused_vectors':reused}
                self.meta.put_manifest(self.key(kind,version),manifest)
            except BaseException:
                if client.has_collection(name): client.drop_collection(name)
                raise
            if old and old['collection']!=name and client.has_collection(old['collection']): client.drop_collection(old['collection'])
            return manifest

    def check_dimension(self,client,manifest):
        schema = client.describe_collection(manifest['collection'])
        dimensions = [int(f['params']['dim']) for f in schema['fields'] if f['name']=='embedding']
        if dimensions != [manifest['dimension']]: raise ServiceError('vector_schema_mismatch','Milvus Schema 与记录的维度不一致')

    def search(self, query, kind, version, top_k, timings=None):
        try: return self._search(query,kind,version,top_k,timings)
        except ServiceError: raise
        except Exception: raise ServiceError('milvus_search_failed','向量检索失败，请检查 Milvus 连接及 Schema')

    def _search(self, query, kind, version, top_k, timings=None):
        from app.core.logging import timed, timed_lock
        timings = timings if timings is not None else {}
        with timed_lock(self.lock,'vector_lock_wait',timings):
            with timed('vector_validation',timings):
                manifest = self.meta.get_manifest(self.key(kind,version))
                if not manifest: raise ServiceError('index_missing','向量索引未构建')
                if manifest['model']!=self.model_signature() or manifest['fingerprint']!=self.meta.fingerprint(kind,version):
                    raise ServiceError('index_stale','数据或向量模型已变化，必须重建索引')
            with timed('vector_connection_load',timings):
                client = self.connect()
                self.check_dimension(client,manifest)
                self.ensure_loaded(client,manifest['collection'])
            with timed('embedding',timings): vector = self.embedding.encode([query])[0]
            if len(vector)!=manifest['dimension']: raise ServiceError('vector_schema_mismatch','查询向量维度与索引不一致')
            with timed('vector_search',timings):
                collection = manifest['collection']
                metric = self.settings.milvus['metric_type']

                def search_batch(limit, expression=''):
                    return client.search(
                        collection_name=collection, data=[vector], anns_field='embedding',
                        limit=limit, filter=expression, output_fields=['source_record_id'],
                        search_params={'metric_type': metric},
                    )[0]

                if top_k is not None:
                    hits = search_batch(top_k)
                else:
                    threshold = self.settings.retrieval.get('medical_text_min_vector_score')
                    limit = min(manifest['count'], 1024)
                    while limit:
                        hits = search_batch(limit)
                        if len(hits) < limit or limit == manifest['count'] or (
                            threshold is not None and hits[-1]['distance'] <= threshold
                        ):
                            break
                        if limit == 8192:
                            # Search disjoint primary-key batches if a single Milvus
                            # search window cannot cover every matching record.
                            ids = [row['id'] for row in self.meta.all(kind, version)]
                            hits = []
                            for start in range(0, len(ids), 1024):
                                batch = ids[start:start + 1024]
                                hits.extend(search_batch(len(batch), 'id in ' + json.dumps(batch)))
                            hits.sort(key=lambda row: row['distance'], reverse=metric != 'L2')
                            break
                        limit = min(limit * 2, 8192, manifest['count'])
                    if not limit:
                        hits = []
                    if threshold is not None:
                        hits = [hit for hit in hits if hit['distance'] > threshold]
            with timed('vector_hydration',timings):
                ids=[h['entity']['source_record_id'] for h in hits]
                allowed = {}
                for start in range(0, len(ids), 1024):
                    allowed.update((r['id'], r)
                                   for r in self.meta.by_ids(kind, version, ids[start:start + 1024]))
                return [{**allowed[h['entity']['source_record_id']], 'vector_score':float(h['distance'])} for h in hits if h['entity']['source_record_id'] in allowed]

    def status(self,kind,version):
        with self.lock:
            manifest = self.meta.get_manifest(self.key(kind,version))
            if not manifest: return {'status':'missing'}
            stale = manifest['model']!=self.model_signature() or manifest['fingerprint']!=self.meta.fingerprint(kind,version)
            try:
                client=self.connect()
                if not client.has_collection(manifest['collection']): return {'status':'missing',**manifest}
                self.check_dimension(client,manifest)
                self.ensure_loaded(client,manifest['collection'])
                count=int(client.query(manifest['collection'],filter='',output_fields=['count(*)'])[0]['count(*)'])
                return {**manifest,'actual_count':count,'status':'stale' if stale else 'ready' if count==manifest['count'] else 'count_mismatch'}
            except Exception as e: return {'status':'unavailable','error_code':e.code if isinstance(e,ServiceError) else 'milvus_status_failed'}

    def close(self):
        if self.client: self.client.close()
        self.client=None
        self.loaded.clear()
