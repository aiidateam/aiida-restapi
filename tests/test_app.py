# test main application

import json
from types import SimpleNamespace

import pytest
from fastapi import APIRouter, FastAPI
from fastapi.testclient import TestClient

from aiida_restapi.config import API_CONFIG
from aiida_restapi.main import PLUGIN_ROUTER_ENTRY_POINT_GROUP, create_app
from aiida_restapi.plugins import PluginRouter


def test_read_only_mode(read_only_app: FastAPI):
    client = TestClient(read_only_app)
    response = client.get('/computers/')
    assert response.status_code == 200
    response = client.post('/computers/', json={'name': 'new_computer'})
    assert response.status_code == 405


def test_read_only_config_is_fixed_when_app_starts(tmp_path, monkeypatch):
    config_file = tmp_path / 'config.json'
    config_file.write_text(json.dumps({'read_only': True}), encoding='utf8')
    monkeypatch.setenv('AIIDA_RESTAPI_CONFIG', str(config_file))
    monkeypatch.delenv('AIIDA_RESTAPI_READ_ONLY', raising=False)
    application = create_app()
    monkeypatch.setenv('AIIDA_RESTAPI_READ_ONLY', '0')

    with TestClient(application) as client:
        assert client.get('/v0/server/info').json()['read_only'] is True
        assert client.post('/v0/computers/', json={'name': 'new'}).status_code == 405


def test_app_loads_configured_profile(tmp_path, monkeypatch):
    config_file = tmp_path / 'config.json'
    config_file.write_text(json.dumps({'profile': 'selected'}), encoding='utf8')
    monkeypatch.setenv('AIIDA_RESTAPI_CONFIG', str(config_file))
    monkeypatch.delenv('AIIDA_RESTAPI_PROFILE', raising=False)
    loaded_profiles = []
    monkeypatch.setattr('aiida.load_profile', loaded_profiles.append)

    create_app()

    assert loaded_profiles == ['selected']


def test_root_path_in_server_and_jsonapi_links(monkeypatch):
    monkeypatch.setenv('AIIDA_RESTAPI_ROOT_PATH', '/proxy')
    application = create_app()

    with TestClient(application, root_path='/proxy') as client:
        response = client.get('/proxy/v0', follow_redirects=False)
        assert response.status_code == 307
        assert response.headers['location'] == '/proxy/v0/server/endpoints/table'
        assert client.get(response.headers['location']).status_code == 200
        response = client.get('/proxy/v0/server/endpoints')
        assert response.status_code == 200
        assert any(item['path'] == '/proxy/v0/users' for item in response.json()['endpoints'])
        response = client.get('/proxy/v0/users/default')
        assert response.status_code == 200
        assert response.json()['data']['links']['self'].startswith('/proxy/v0/users/')


def test_only_versioned_api_root_redirects():
    with TestClient(create_app()) as client:
        assert client.get('/', follow_redirects=False).status_code == 404
        response = client.get(API_CONFIG['PREFIX'], follow_redirects=False)
        assert response.status_code == 307
        assert response.headers['location'] == '/v0/server/endpoints/table'
        assert client.get(response.headers['location']).status_code == 200
        assert client.get('/v0/v0', follow_redirects=False).status_code == 404


def test_registered_router_plugin_is_mounted_under_its_entry_point_name(monkeypatch):
    read_router = APIRouter()
    write_router = APIRouter()

    @read_router.get('/health')
    async def health():
        return {'status': 'ok'}

    @write_router.post('/mutate')
    async def mutate():
        return {'written': True}

    plugin = PluginRouter(
        read_router=read_router,
        write_router=write_router,
    )
    entry_point = SimpleNamespace(
        name='test_plugin',
        load=lambda: plugin,
    )
    monkeypatch.setattr(
        'aiida_restapi.main.entry_points',
        lambda *, group: [entry_point] if group == PLUGIN_ROUTER_ENTRY_POINT_GROUP else [],
    )

    client = TestClient(create_app())
    response = client.get('/v0/plugins/test_plugin/health')

    assert response.status_code == 200
    assert response.json() == {'status': 'ok'}
    response = client.post('/v0/plugins/test_plugin/mutate')
    assert response.status_code == 200
    assert response.json() == {'written': True}


def test_registered_router_plugin_is_mounted_in_read_only_mode(
    monkeypatch,
):
    read_router = APIRouter()
    write_router = APIRouter()
    writes = []

    @read_router.get('/health')
    async def health():
        return {'status': 'ok'}

    @read_router.post('/lookup')
    async def lookup():
        return {'result': 'found'}

    @write_router.post('/mutate')
    async def mutate():
        writes.append('plugin write')
        return {'written': True}

    plugin = PluginRouter(
        read_router=read_router,
        write_router=write_router,
    )
    entry_point = SimpleNamespace(
        name='test_plugin',
        load=lambda: plugin,
    )
    monkeypatch.setenv('AIIDA_RESTAPI_READ_ONLY', '1')
    monkeypatch.setattr(
        'aiida_restapi.main.entry_points',
        lambda *, group: [entry_point] if group == PLUGIN_ROUTER_ENTRY_POINT_GROUP else [],
    )

    client = TestClient(create_app())
    assert client.get('/v0/plugins/test_plugin/health').status_code == 200
    response = client.post('/v0/plugins/test_plugin/lookup')
    assert response.status_code == 200
    assert response.json() == {'result': 'found'}

    response = client.post('/v0/plugins/test_plugin/mutate')
    assert response.status_code == 404
    assert writes == []


@pytest.mark.parametrize(
    'name, router, error_type, error_message',
    [
        ('bad/name', APIRouter(), ValueError, 'Invalid router plugin name'),
        ('not_a_router', object(), TypeError, 'must resolve to a PluginRouter'),
    ],
)
def test_invalid_router_plugins_fail_app_creation(
    monkeypatch,
    name,
    router,
    error_type,
    error_message,
):
    entry_point = SimpleNamespace(
        name=name,
        load=lambda: router,
    )
    monkeypatch.setattr(
        'aiida_restapi.main.entry_points',
        lambda *, group: [entry_point] if group == PLUGIN_ROUTER_ENTRY_POINT_GROUP else [],
    )

    with pytest.raises(error_type, match=error_message):
        create_app()


def test_plugin_router_requires_at_least_one_router():
    with pytest.raises(ValueError, match='must provide'):
        PluginRouter()
