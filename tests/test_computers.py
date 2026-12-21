"""Test the /computers endpoint"""

from __future__ import annotations

import pytest
from aiida import orm
from fastapi.testclient import TestClient


def test_get_computer_schema(client: TestClient):
    """Test retrieving the computer schema."""
    response = client.get('/computers/schema')
    assert response.status_code == 200
    result = response.json()
    assert 'properties' in result
    assert sorted(result['properties'].keys()) == sorted(orm.Computer.fields.keys())


def test_get_computer_projections(client: TestClient):
    """Test get projections for computer."""
    response = client.get('/computers/projections')
    assert response.status_code == 200
    assert response.json() == sorted(orm.Computer.fields.keys())


@pytest.mark.usefixtures('default_computers')
def test_get_computers(client: TestClient):
    """Test listing existing computer."""
    response = client.get('/computers/')
    assert response.status_code == 200
    assert len(response.json()['data']) == 2


def test_get_computer(client: TestClient, default_computers: list[int | None]):
    """Test retrieving a single computer."""
    for comp_id in default_computers:
        response = client.get(f'/computers/{comp_id}')
        assert response.status_code == 200


def test_get_computer_by_pk(client: TestClient):
    """Test retrieving a computer by PK."""
    computer = orm.Computer(
        label='test_computer_pk',
        hostname='localhost',
        transport_type='core.local',
        scheduler_type='core.direct',
    ).store()
    response = client.get(f'/computers/{computer.pk}')
    assert response.status_code == 200
    assert response.json()['data']['id'] == str(computer.pk)


def test_get_computer_metadata(client: TestClient):
    """Test retrieving the metadata of a single computer."""
    metadata = {
        'workdir': '/tmp/aiida',
        'minimum_scheduler_poll_interval': 15,
        'default_mpiprocs_per_machine': 2,
    }
    computer = orm.Computer(
        label='meta_comp',
        hostname='localhost',
        transport_type='core.local',
        scheduler_type='core.direct',
        metadata=metadata,
    ).store()

    response = client.get(f'/computers/{computer.pk}/metadata')
    assert response.status_code == 200
    assert response.json()['data']['attributes'] == metadata


def test_computer_configuration_status_does_not_expose_auth_params(client: TestClient):
    """Report default-user configuration and enabled state without authentication parameters."""
    computer = orm.Computer(
        label='config-status',
        hostname='localhost',
        transport_type='core.local',
        scheduler_type='core.direct',
    ).store()
    other_user = orm.User(email='other@example.test').store()
    computer.configure(user=other_user, safe_interval=15.0)
    configured_computer = orm.Computer(
        label='configured-status',
        hostname='localhost',
        transport_type='core.local',
        scheduler_type='core.direct',
    ).store()
    authinfo = configured_computer.configure(safe_interval=12.0)
    authinfo.enabled = False
    enabled_computer = orm.Computer(
        label='enabled-status',
        hostname='localhost',
        transport_type='core.local',
        scheduler_type='core.direct',
    ).store()
    enabled_computer.configure()
    response = client.get(f'/computers/{computer.uuid}/configuration')
    assert response.status_code == 200
    assert response.json()['data']['attributes'] == {'configured': False}

    response = client.get(f'/computers/{configured_computer.uuid}/configuration')
    assert response.status_code == 200
    assert response.json()['data']['id'] == configured_computer.uuid
    assert response.json()['data']['attributes'] == {'configured': True, 'enabled': False}
    assert 'safe_interval' not in response.text

    response = client.get(f'/computers/{enabled_computer.uuid}/configuration')
    assert response.status_code == 200
    assert response.json()['data']['attributes'] == {'configured': True, 'enabled': True}


def test_computer_configuration_status_missing_computer(client: TestClient):
    """A missing Computer returns a JSON:API not-found error."""
    response = client.get('/computers/00000000-0000-0000-0000-000000000000/configuration')
    assert response.status_code == 404
    assert response.json()['errors'][0]['status'] == '404'


def test_computer_configuration_status_available_read_only(read_only_app):
    """Configuration status remains available when writes are disabled."""
    computer = orm.Computer(
        label='readonly-config-status',
        hostname='localhost',
        transport_type='core.local',
        scheduler_type='core.direct',
    ).store()
    with TestClient(read_only_app) as readonly_client:
        response = readonly_client.get(f'/computers/{computer.uuid}/configuration')
    assert response.status_code == 200
    assert response.json()['data']['attributes'] == {'configured': False}


def test_create_computer(client: TestClient):
    """Test creating a new computer."""
    response = client.post(
        '/computers',
        json={
            'label': 'test_comp',
            'hostname': 'fake_host',
            'transport_type': 'core.local',
            'scheduler_type': 'core.pbspro',
        },
    )
    assert response.status_code == 200, response.content
    attributes = response.json()['data']['attributes']
    assert attributes['label'] == 'test_comp'
    assert attributes['hostname'] == 'fake_host'
    assert attributes['transport_type'] == 'core.local'
    assert attributes['scheduler_type'] == 'core.pbspro'
