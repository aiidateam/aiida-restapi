# test main application

import json
from io import BytesIO
from types import SimpleNamespace

import httpx
import pytest
from aiida import orm
from fastapi import APIRouter, FastAPI, WebSocket, WebSocketDisconnect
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


def test_read_only_config_is_fixed_when_app_starts(tmp_path, monkeypatch, aiida_profile):
    config_file = tmp_path / 'config.json'
    config_file.write_text(json.dumps({'read_only': True}), encoding='utf8')
    monkeypatch.setenv('AIIDA_RESTAPI_CONFIG', str(config_file))
    monkeypatch.delenv('AIIDA_RESTAPI_READ_ONLY', raising=False)
    application = create_app()
    monkeypatch.setenv('AIIDA_RESTAPI_READ_ONLY', '0')

    with TestClient(application) as client:
        assert client.get('/v0/server/info').json()['read_only'] is True
        assert client.post(f'/v0/profiles/{aiida_profile.uuid}/computers/', json={'name': 'new'}).status_code == 405


def test_restart_is_unavailable_without_cli_owner(monkeypatch, aiida_profile):
    monkeypatch.setenv('AIIDA_RESTAPI_READ_ONLY', '0')
    with TestClient(create_app()) as client:
        response = client.post('/v0/server/restart')
        assert response.status_code == 503
        assert response.headers['content-type'].startswith('application/vnd.api+json')
        assert response.json()['errors'][0]['title'] == 'RestartUnavailable'


def test_restart_is_not_mounted_read_only(monkeypatch, aiida_profile):
    monkeypatch.setenv('AIIDA_RESTAPI_READ_ONLY', '1')
    with TestClient(create_app()) as client:
        assert client.post('/v0/server/restart').status_code == 404


@pytest.mark.anyio
async def test_restart_is_accepted_once_and_scheduled_after_response(monkeypatch, aiida_profile):
    from aiida_restapi.cli.server import RestartController

    monkeypatch.setenv('AIIDA_RESTAPI_READ_ONLY', '0')
    application = create_app()
    server = SimpleNamespace(should_exit=False)
    application.state.restart_controller = RestartController(server)
    shutdown_at_response = []

    async def observing_app(scope, receive, send):
        async def observe(message):
            await send(message)
            if message['type'] == 'http.response.body' and not message.get('more_body', False):
                shutdown_at_response.append(server.should_exit)

        await application(scope, receive, observe)

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=observing_app), base_url='http://test') as client:
        response = await client.post('/v0/server/restart')
        assert response.status_code == 202
        assert response.content == b''
        assert shutdown_at_response == [False]
        assert server.should_exit is True
        response = await client.post('/v0/server/restart')
        assert response.status_code == 409
        assert response.json()['errors'][0]['title'] == 'RestartConflict'


def test_app_loads_configured_profile(tmp_path, monkeypatch, aiida_profile):
    config_file = tmp_path / 'config.json'
    config_file.write_text(json.dumps({'profile': 'selected'}), encoding='utf8')
    monkeypatch.setenv('AIIDA_RESTAPI_CONFIG', str(config_file))
    monkeypatch.delenv('AIIDA_RESTAPI_PROFILE', raising=False)
    loaded_profiles = []

    def load_profile(name):
        loaded_profiles.append(name)
        return aiida_profile

    monkeypatch.setattr('aiida_restapi.main.load_profile', load_profile)

    create_app()

    assert loaded_profiles == ['selected']


def test_warns_when_storage_session_cleanup_is_unsupported(monkeypatch, aiida_profile, caplog):
    manager = SimpleNamespace(get_profile_storage=object)
    monkeypatch.setattr('aiida_restapi.main.get_manager', lambda: manager)

    create_app()

    assert 'does not support REST session cleanup' in caplog.text


def test_root_path_in_server_and_jsonapi_links(monkeypatch, aiida_profile):
    monkeypatch.setenv('AIIDA_RESTAPI_ROOT_PATH', '/proxy')
    application = create_app()

    with TestClient(application, root_path='/proxy') as client:
        response = client.get('/proxy/v0', follow_redirects=False)
        assert response.status_code == 307
        assert response.headers['location'] == '/proxy/v0/server/endpoints/table'
        assert client.get(response.headers['location']).status_code == 200
        response = client.get('/proxy/v0/server/endpoints')
        assert response.status_code == 200
        assert any(item['path'] == '/proxy/v0/profiles/{profile_uuid}/users' for item in response.json()['endpoints'])
        response = client.get(f'/proxy/v0/profiles/{aiida_profile.uuid}/users/default')
        assert response.status_code == 200
        assert response.json()['data']['links']['self'].startswith(f'/proxy/v0/profiles/{aiida_profile.uuid}/users/')
        node_type = client.get('/proxy/v0/nodes/types').json()[0]
        assert set(node_type) == {'label', 'node_type', 'projections', 'node_schema'}
        for field, suffix in (('projections', 'projections'), ('node_schema', 'schema')):
            assert node_type[field].startswith(f'/proxy/v0/nodes/{suffix}?type=')
            assert client.get(node_type[field]).status_code == 200
        page = client.get(f'/proxy/v0/profiles/{aiida_profile.uuid}/tests/nodes/mutate')
        assert page.status_code == 200
        assert 'data-metadata-prefix="/proxy/v0"' in page.text
        assert f'data-api-prefix="/proxy/v0/profiles/{aiida_profile.uuid}"' in page.text
        assert '"/nodes/schema?type="' in page.text


def test_querybuilder_page_respects_root_path(monkeypatch, aiida_profile):
    monkeypatch.setenv('AIIDA_RESTAPI_ROOT_PATH', '/proxy')

    with TestClient(create_app(), root_path='/proxy') as client:
        page = client.get(f'/proxy/v0/profiles/{aiida_profile.uuid}/tests/querybuilder')
        assert page.status_code == 200
        assert f'data-api-prefix="/proxy/v0/profiles/{aiida_profile.uuid}"' in page.text


def test_root_path_in_repository_links(monkeypatch, aiida_profile):
    monkeypatch.setenv('AIIDA_RESTAPI_ROOT_PATH', '/proxy')
    node = orm.Data()
    node.base.repository.put_object_from_filelike(BytesIO(b'contents'), 'a&b.txt')
    node.store()
    prefix = f'/proxy/v0/profiles/{aiida_profile.uuid}/nodes/{node.uuid}'

    with TestClient(create_app(), root_path='/proxy') as client:
        response = client.get(prefix)
        assert response.status_code == 200
        metadata_link = response.json()['data']['relationships']['repository_metadata']['links']['related']
        assert metadata_link == f'{prefix}/repo/metadata'
        metadata = client.get(metadata_link).json()['data']['attributes']
        download = metadata['a&b.txt']['download']
        assert download == f'{prefix}/repo/contents?filename=a%26b.txt'
        assert client.get(download).content == b'contents'


def test_only_versioned_api_root_redirects():
    with TestClient(create_app()) as client:
        assert client.get('/', follow_redirects=False).status_code == 404
        response = client.get(API_CONFIG['PREFIX'], follow_redirects=False)
        assert response.status_code == 307
        assert response.headers['location'] == '/v0/server/endpoints/table'
        assert client.get(response.headers['location']).status_code == 200
        assert client.get('/v0/v0', follow_redirects=False).status_code == 404


def test_profile_discovery_and_guard(aiida_profile):
    with TestClient(create_app()) as client:
        response = client.get('/v0/profiles')
        assert response.status_code == 200
        assert response.headers['content-type'].startswith('application/vnd.api+json')
        assert response.json()['data'] == [
            {'id': aiida_profile.uuid, 'type': 'profiles', 'attributes': {'name': aiida_profile.name}}
        ]
        assert client.get('/v0/users').status_code == 404
        assert client.get(f'/v0/profiles/{aiida_profile.uuid}/users/default').status_code == 200

        response = client.get('/v0/profiles/00000000000000000000000000000000/users/default')
        assert response.status_code == 409
        assert response.json()['errors'][0]['title'] == 'ProfileUnavailable'
        assert client.get('/v0/profiles/not-a-uuid/users/default').status_code == 422


@pytest.mark.parametrize(
    'path, scoped_status',
    [
        ('/users/schema', 422),
        ('/computers/schema', 422),
        ('/groups/schema', 422),
        ('/nodes/schema', 422),
        ('/users/projections', 422),
        ('/computers/projections', 422),
        ('/groups/projections', 422),
        ('/nodes/projections', 422),
        ('/nodes/types', 422),
        ('/nodes/download-formats', 422),
        ('/entry-points/calculations', 404),
    ],
)
def test_metadata_is_global_and_available_read_only(read_only_app, aiida_profile, path, scoped_status):
    with TestClient(read_only_app) as client:
        assert client.get(f'/v0{path}').status_code == 200
        # Scoped entity metadata paths instead match the identifier route.
        assert client.get(f'/v0/profiles/{aiida_profile.uuid}{path}').status_code == scoped_status
        unavailable_status = 409 if scoped_status == 422 else 404
        assert client.get(f'/v0/profiles/00000000000000000000000000000000{path}').status_code == unavailable_status


def test_profile_guard_prevents_plugin_writes(monkeypatch, aiida_profile):
    writes = []
    router = APIRouter()

    @router.post('/mutate')
    async def mutate():
        writes.append(True)
        return {'written': True}

    entry_point = SimpleNamespace(name='test_plugin', load=lambda: PluginRouter(write_router=router))
    monkeypatch.setattr(
        'aiida_restapi.main.entry_points',
        lambda *, group: [entry_point] if group == PLUGIN_ROUTER_ENTRY_POINT_GROUP else [],
    )
    with TestClient(create_app()) as client:
        assert (
            client.post('/v0/profiles/00000000000000000000000000000000/plugins/test_plugin/mutate').status_code == 409
        )
        assert writes == []
        assert client.post(f'/v0/profiles/{aiida_profile.uuid}/plugins/test_plugin/mutate').status_code == 200
        assert writes == [True]


def test_profile_guard_applies_to_plugin_websockets(monkeypatch, aiida_profile):
    router = APIRouter()
    connections = []

    @router.websocket('/interactive')
    async def interactive(websocket: WebSocket):
        connections.append(True)
        await websocket.accept()
        await websocket.send_json({'status': 'connected'})
        await websocket.close()

    entry_point = SimpleNamespace(name='test_plugin', load=lambda: PluginRouter(write_router=router))
    monkeypatch.setattr(
        'aiida_restapi.main.entry_points',
        lambda *, group: [entry_point] if group == PLUGIN_ROUTER_ENTRY_POINT_GROUP else [],
    )
    monkeypatch.setenv('AIIDA_RESTAPI_READ_ONLY', '0')
    with TestClient(create_app()) as client:
        with pytest.raises(WebSocketDisconnect) as error:
            with client.websocket_connect(
                '/v0/profiles/00000000000000000000000000000000/plugins/test_plugin/interactive'
            ):
                pass
        assert error.value.code == 1008
        assert connections == []
        with client.websocket_connect(f'/v0/profiles/{aiida_profile.uuid}/plugins/test_plugin/interactive') as socket:
            assert socket.receive_json() == {'status': 'connected'}
        assert connections == [True]
        with monkeypatch.context() as patch:
            patch.setattr('aiida_restapi.profiles.get_profile', lambda: None)
            with pytest.raises(WebSocketDisconnect) as error:
                with client.websocket_connect(f'/v0/profiles/{aiida_profile.uuid}/plugins/test_plugin/interactive'):
                    pass
            assert error.value.code == 1008
        assert connections == [True]

    monkeypatch.setenv('AIIDA_RESTAPI_READ_ONLY', '1')
    with TestClient(create_app()) as client:
        with pytest.raises(WebSocketDisconnect):
            with client.websocket_connect(f'/v0/profiles/{aiida_profile.uuid}/plugins/test_plugin/interactive'):
                pass
        assert connections == [True]


@pytest.mark.parametrize('path', ['/daemon/start', '/processes/123/play'])
def test_profile_guard_prevents_builtin_operations(path):
    with TestClient(create_app()) as client:
        response = client.post(f'/v0/profiles/00000000000000000000000000000000{path}')
    assert response.status_code == 409
    assert response.json()['errors'][0]['title'] == 'ProfileUnavailable'


def test_profile_guard_rejects_manager_profile_drift(monkeypatch, aiida_profile):
    application = create_app()
    monkeypatch.setattr('aiida_restapi.profiles.get_profile', lambda: None)
    with TestClient(application) as client:
        response = client.post(f'/v0/profiles/{aiida_profile.uuid}/daemon/start')
    assert response.status_code == 409
    assert response.json()['errors'][0]['title'] == 'ProfileUnavailable'


def test_registered_router_plugin_is_mounted_under_its_entry_point_name(monkeypatch, aiida_profile):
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
    response = client.get(f'/v0/profiles/{aiida_profile.uuid}/plugins/test_plugin/health')

    assert response.status_code == 200
    assert response.json() == {'status': 'ok'}
    response = client.post(f'/v0/profiles/{aiida_profile.uuid}/plugins/test_plugin/mutate')
    assert response.status_code == 200
    assert response.json() == {'written': True}


def test_registered_router_plugin_is_mounted_in_read_only_mode(
    monkeypatch,
    aiida_profile,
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
    prefix = f'/v0/profiles/{aiida_profile.uuid}/plugins/test_plugin'
    assert client.get(f'{prefix}/health').status_code == 200
    response = client.post(f'{prefix}/lookup')
    assert response.status_code == 200
    assert response.json() == {'result': 'found'}

    response = client.post(f'{prefix}/mutate')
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
