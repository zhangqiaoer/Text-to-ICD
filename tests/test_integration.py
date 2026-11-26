"""Explicit opt-in: never download model weights as a unit-test side effect."""
import os
import subprocess
import pytest
from app.services.embedding import EmbeddingService
from app.services.reranker import RerankerService
from app.repositories.milvus import MilvusRepository
from tests.test_vectors import Embedding

pytestmark=pytest.mark.integration

@pytest.mark.skipif(os.getenv('RUN_MODEL_INTEGRATION')!='1',reason='set RUN_MODEL_INTEGRATION=1')
def test_real_embedding_reranker():
    from app.core.config import get_settings
    cfg=get_settings()
    e=EmbeddingService(cfg.embedding);r=RerankerService(cfg.reranker)
    try:
        assert len(e.encode(['2型糖尿病'])[0])==1024
        scores=r.rank('糖尿病',[{'searchable_text':'2型糖尿病'},{'searchable_text':'晴天'}])
        assert scores[0]['searchable_text']=='2型糖尿病'
    finally: e.close();r.close()

@pytest.mark.skipif(os.getenv('RUN_MILVUS_INTEGRATION')!='1',reason='set RUN_MILVUS_INTEGRATION=1')
def test_real_milvus_lite(settings,repo):
    settings.embedding.dimension=2
    v=MilvusRepository(settings,repo,Embedding())
    try:
        assert v.build('disease','test')['count']==4
        assert v.search('糖尿病','disease','test',1)[0]['clinical_code']=='E11.900x001'
        assert v.status('disease','test')['status']=='ready'
    finally: v.close()
    reopened=MilvusRepository(settings,repo,Embedding())
    try:
        assert reopened.search('糖尿病','disease','test',1)[0]['clinical_code']=='E11.900x001'
        assert reopened.status('disease','test')['status']=='ready'
    finally: reopened.close()

@pytest.mark.skipif(os.getenv('RUN_DOCKER_INTEGRATION')!='1',reason='set RUN_DOCKER_INTEGRATION=1; Docker and .env required')
def test_docker_health():
    subprocess.run(['docker','compose','up','--build','-d','--wait'],check=True,timeout=900)
    import httpx
    assert httpx.get('http://127.0.0.1:8006/api/v1/health',trust_env=False).json()['status']=='ok'
