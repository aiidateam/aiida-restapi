# test main application

from types import SimpleNamespace

import pytest
from fastapi import APIRouter, FastAPI
from fastapi.testclient import TestClient

from aiida_restapi.config import API_CONFIG
from aiida_restapi.main import PLUGIN_ROUTER_ENTRY_POINT_GROUP, create_app


def test_read_only_mode(read_only_app: FastAPI):
    client = TestClient(read_only_app)
    response = client.get('/computers/')
    assert response.status_code == 200
    response = client.post('/computers/', json={'name': 'new_computer'})
    assert response.status_code == 405


def test_route_redirects(app: FastAPI):
    client = TestClient(app)
    response = client.get('/')
    assert response.status_code == 200
    assert '/endpoints' in response.url.path
    response = client.get(API_CONFIG['PREFIX'])
    assert response.status_code == 200
    assert '/endpoints' in response.url.path


def test_registered_router_plugin_is_mounted_under_its_entry_point_name(monkeypatch):
    router = APIRouter()

    @router.get('/health')
    async def health():
        return {'status': 'ok'}

    entry_point = SimpleNamespace(
        name='test_plugin',
        load=lambda: router,
    )
    monkeypatch.setattr(
        'aiida_restapi.main.entry_points',
        lambda *, group: [entry_point] if group == PLUGIN_ROUTER_ENTRY_POINT_GROUP else [],
    )

    response = TestClient(create_app()).get('/v0/plugins/test_plugin/health')

    assert response.status_code == 200
    assert response.json() == {'status': 'ok'}


def test_registered_router_plugin_is_mounted_in_read_only_mode(
    monkeypatch,
):
    router = APIRouter()

    @router.get('/health')
    async def health():
        return {'status': 'ok'}

    entry_point = SimpleNamespace(
        name='test_plugin',
        load=lambda: router,
    )
    monkeypatch.setenv('AIIDA_RESTAPI_READ_ONLY', '1')
    monkeypatch.setattr(
        'aiida_restapi.main.entry_points',
        lambda *, group: [entry_point] if group == PLUGIN_ROUTER_ENTRY_POINT_GROUP else [],
    )

    response = TestClient(create_app()).get('/v0/plugins/test_plugin/health')

    assert response.status_code == 200


@pytest.mark.parametrize(
    'name, router, error_type, error_message',
    [
        ('bad/name', APIRouter(), ValueError, 'Invalid router plugin name'),
        ('not_a_router', object(), TypeError, 'must resolve to a FastAPI APIRouter'),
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
