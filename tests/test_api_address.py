import pytest
from app.core.config import api_base_url

@pytest.mark.parametrize('host,expected',[('127.0.0.1','127.0.0.1'),('0.0.0.0','127.0.0.1'),('::1','[::1]')])
def test_clients_follow_configured_api_port(monkeypatch,settings,host,expected):
    for name in ('API_BASE_URL','API_HOST','API_PORT'): monkeypatch.delenv(name,raising=False)
    settings.api.update(host=host,port=18006)
    monkeypatch.setattr('app.core.config.get_settings',lambda:settings)
    assert api_base_url()==f'http://{expected}:18006'

def test_explicit_address_and_launcher_overrides(monkeypatch,settings):
    monkeypatch.setattr('app.core.config.get_settings',lambda:settings)
    monkeypatch.delenv('API_BASE_URL',raising=False)
    monkeypatch.setenv('API_HOST','127.0.0.2')
    monkeypatch.setenv('API_PORT','18007')
    assert api_base_url()=='http://127.0.0.2:18007'
    monkeypatch.setenv('API_BASE_URL','http://api:8005/')
    assert api_base_url()=='http://api:8005'
