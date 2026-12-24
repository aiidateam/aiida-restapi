# test the server router

import warnings
from uuid import UUID

from bs4 import BeautifulSoup
from fastapi.testclient import TestClient

from aiida_restapi.config import API_CONFIG
from aiida_restapi.main import create_app


def test_get_server_info_reports_loaded_profile(client: TestClient, aiida_profile):
    response = client.get('/v0/server/info')

    assert response.status_code == 200
    assert response.json()['profile_name'] == aiida_profile.name
    assert response.json()['profile_uuid'] == aiida_profile.uuid
    assert response.json()['read_only'] is False


def test_get_server_info_without_loaded_profile(client: TestClient, monkeypatch):
    monkeypatch.setattr('aiida_restapi.routers.server.get_profile', lambda: None)

    response = client.get('/v0/server/info')

    assert response.status_code == 200
    assert response.json()['profile_name'] is None
    assert response.json()['profile_uuid'] is None


def test_server_instance_id_is_stable_and_distinct_per_app(aiida_profile, monkeypatch):
    monkeypatch.setenv('AIIDA_RESTAPI_READ_ONLY', '1')
    with TestClient(create_app()) as first, TestClient(create_app()) as second:
        response = first.get('/v0/server/info')
        instance_id = response.json()['instance_id']
        assert str(UUID(instance_id)) == instance_id
        assert response.headers['cache-control'] == 'no-store'
        assert first.get('/v0/server/info').json()['instance_id'] == instance_id
        assert second.get('/v0/server/info').json()['instance_id'] != instance_id


def test_calculation_entry_points_are_available_in_read_only_mode(read_only_app, monkeypatch):
    monkeypatch.setattr(
        'aiida_restapi.routers.entry_points.get_entry_point_names',
        lambda group: ['example.second', 'example.first', 'example.first'] if group == 'aiida.calculations' else [],
    )
    response = TestClient(read_only_app).get('/v0/entry-points/calculations')
    assert response.status_code == 200
    assert response.headers['content-type'].startswith('application/vnd.api+json')
    assert response.json()['data'] == [
        {'type': 'calculation-entry-points', 'id': 'example.first', 'attributes': {'name': 'example.first'}},
        {'type': 'calculation-entry-points', 'id': 'example.second', 'attributes': {'name': 'example.second'}},
    ]


def test_get_server_endpoints(client: TestClient):
    response = client.get('/server/endpoints')
    assert response.status_code == 200
    data = response.json()
    assert 'endpoints' in data
    assert isinstance(data['endpoints'], list)
    assert len(data['endpoints']) > 0
    assert not any(endpoint['path'] == f'{API_CONFIG["PREFIX"]}/graphql' for endpoint in data['endpoints'])
    for endpoint in data['endpoints']:
        assert 'path' in endpoint
        assert 'group' in endpoint
        assert 'methods' in endpoint
        assert 'description' in endpoint
    ordered_groups = [endpoint['group'] for endpoint in data['endpoints']]
    assert None in ordered_groups
    assert ordered_groups == sorted(ordered_groups, key=lambda group: (group is None, group or ''))
    groups = {endpoint['path']: endpoint['group'] for endpoint in data['endpoints']}
    assert groups['/v0/profiles'] == 'profiles'
    assert groups['/v0/profiles/{profile_uuid}/nodes'] == 'nodes'
    assert groups['/v0/profiles/{profile_uuid}/computers'] == 'computers'
    for entity in ('users', 'computers', 'groups', 'nodes'):
        assert groups[f'/v0/{entity}/schema'] == entity
        assert groups[f'/v0/{entity}/projections'] == entity
    assert groups['/v0/nodes/types'] == 'nodes'
    assert groups['/v0/nodes/download-formats'] == 'nodes'
    assert groups['/v0/entry-points/calculations'] == 'entry-points'


def test_get_server_endpoints_table(client: TestClient):
    response = client.get('/server/endpoints/table')
    assert response.status_code == 200
    assert 'text/html' in response.headers['content-type']

    bs = BeautifulSoup(response.text, 'html.parser')
    assert bs.find('table') is not None
    assert len(bs.find_all('th')) == 4

    tbody = bs.find('tbody')
    assert tbody is not None

    listed_endpoints = client.get('/server/endpoints').json()['endpoints']
    assert [(row.find_all('td')[0].get_text(), row.find_all('td')[1].get_text()) for row in tbody.find_all('tr')] == [
        (endpoint['path'], endpoint['group'] or '-') for endpoint in listed_endpoints
    ]

    for row in tbody.find_all('tr'):
        cols = row.find_all('td')
        path = cols[0].get_text()

        # Profile-scoped routes are grouped by the resource after the profile prefix.
        if (group := cols[1].get_text()) != '-':
            resource_path = path.removeprefix(f'{API_CONFIG["PREFIX"]}/profiles/{{profile_uuid}}')
            if resource_path == path:
                resource_path = path.removeprefix(API_CONFIG['PREFIX'])
            assert resource_path.startswith(f'/{group}')

        # Check that those endpoints that should be links are indeed links
        methods = set(cols[2].get_text().split(', '))
        if 'GET' in methods and methods <= {'GET', 'HEAD'} and '{' not in path:
            assert cols[0].find('a') is not None
        else:
            assert cols[0].find('a') is None


def test_get_server_endpoints_table_suppresses_ineffective_alias_warning():
    app = create_app()
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter('always')
        response = TestClient(app).get(f'{API_CONFIG["PREFIX"]}/server/endpoints/table')

    assert response.status_code == 200
    assert not any("The 'alias' attribute" in str(warning.message) for warning in caught)
