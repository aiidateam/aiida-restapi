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


def test_configure_computer_merges_options_without_exposing_them(client: TestClient):
    """Configure the default user and preserve omitted options on a subsequent update."""
    computer = orm.Computer(
        label='configure-local',
        hostname='localhost',
        transport_type='core.local',
        scheduler_type='core.direct',
    ).store()
    url = f'/computers/{computer.uuid}/configuration'
    resource = {'type': 'computer-configuration', 'id': computer.uuid}
    response = client.patch(
        url, json={'data': {**resource, 'attributes': {'safe_interval': 2.5, 'use_login_shell': False}}}
    )
    assert response.status_code == 200
    assert response.json()['data']['attributes'] == {'configured': True, 'enabled': True}
    assert 'safe_interval' not in response.text

    response = client.patch(url, json={'data': {**resource, 'attributes': {'safe_interval': 4.0}}})
    assert response.status_code == 200
    user_id = orm.User.collection.get_default().pk
    authinfo = orm.AuthInfo.collection.get(dbcomputer_id=computer.pk, aiidauser_id=user_id)
    assert authinfo.get_auth_params() == {'safe_interval': 4.0, 'use_login_shell': False}


@pytest.mark.parametrize(
    'options',
    [
        {'key_policy': 'AutoAddPolicy'},
        {'key_policy': 'WarningPolicy'},
        {'authentication_script': 'sensitive-example'},
        {'username': None},
        {'username': 3, 'key_filename': 'sensitive-example'},
    ],
)
def test_configure_ssh_rejects_unsafe_or_invalid_options_without_reflecting_input(client: TestClient, options):
    """Reject unsafe transport settings and never echo supplied configuration values in errors."""
    computer = orm.Computer(
        label='configure-ssh-invalid',
        hostname='example.test',
        transport_type='core.ssh',
        scheduler_type='core.direct',
    ).store()
    response = client.patch(
        f'/computers/{computer.uuid}/configuration',
        json={'data': {'type': 'computer-configuration', 'id': computer.uuid, 'attributes': options}},
    )
    assert response.status_code == 422
    assert 'sensitive-example' not in response.text
    assert client.get(f'/computers/{computer.uuid}/configuration').json()['data']['attributes'] == {'configured': False}


def test_configure_ssh_requires_strict_host_key_policy(client: TestClient):
    """An existing permissive policy must be explicitly replaced with RejectPolicy."""
    computer = orm.Computer(
        label='configure-ssh',
        hostname='example.test',
        transport_type='core.ssh',
        scheduler_type='core.direct',
    ).store()
    computer.configure(key_policy='WarningPolicy')
    url = f'/computers/{computer.uuid}/configuration'
    resource = {'type': 'computer-configuration', 'id': computer.uuid}
    response = client.patch(url, json={'data': {**resource, 'attributes': {'username': 'someone'}}})
    assert response.status_code == 422
    response = client.patch(
        url,
        json={
            'data': {
                **resource,
                'attributes': {'username': 'someone', 'key_policy': 'RejectPolicy', 'load_system_host_keys': True},
            }
        },
    )
    assert response.status_code == 200
    assert response.json()['data']['attributes'] == {'configured': True, 'enabled': True}
    user_id = orm.User.collection.get_default().pk
    authinfo = orm.AuthInfo.collection.get(dbcomputer_id=computer.pk, aiidauser_id=user_id)
    assert authinfo.get_auth_params()['key_policy'] == 'RejectPolicy'


@pytest.mark.parametrize(
    ('transport_type', 'attributes', 'resource_id'),
    [
        ('core.ssh_async', {}, None),
        ('core.local', {'username': 'someone'}, None),
        ('core.local', {}, 'incorrect-id'),
    ],
)
def test_configure_rejects_unsupported_transport_options_and_wrong_id(
    client: TestClient, transport_type, attributes, resource_id
):
    """Reject unsupported settings and mismatched resource IDs before creating AuthInfo."""
    computer = orm.Computer(
        label='configure-rejected',
        hostname='localhost',
        transport_type=transport_type,
        scheduler_type='core.direct',
    ).store()
    url = f'/computers/{computer.uuid}/configuration'
    response = client.patch(
        url,
        json={'data': {'type': 'computer-configuration', 'id': resource_id or computer.uuid, 'attributes': attributes}},
    )
    assert response.status_code == 422
    assert client.get(url).json()['data']['attributes'] == {'configured': False}


def test_configure_ssh_updates_and_preserves_proxy_command(client: TestClient):
    """Proxy commands can be set, retained in partial updates, and cleared."""
    computer = orm.Computer(
        label='existing-proxy-command',
        hostname='example.test',
        transport_type='core.ssh',
        scheduler_type='core.direct',
    ).store()
    command = 'custom-proxy --connect example.test'
    url = f'/computers/{computer.uuid}/configuration'
    resource = {'type': 'computer-configuration', 'id': computer.uuid}
    response = client.patch(url, json={'data': {**resource, 'attributes': {'proxy_command': command}}})
    assert response.status_code == 200, response.text
    assert command not in response.text
    response = client.patch(url, json={'data': {**resource, 'attributes': {'username': 'someone'}}})
    assert response.status_code == 200, response.text
    assert computer.get_authinfo(orm.User.collection.get_default()).get_auth_params()['proxy_command'] == command
    response = client.patch(url, json={'data': {**resource, 'attributes': {'proxy_command': ''}}})
    assert response.status_code == 200, response.text
    assert computer.get_authinfo(orm.User.collection.get_default()).get_auth_params()['proxy_command'] == ''


@pytest.mark.parametrize(('configured', 'expected'), [(False, True), (True, False)])
def test_configure_rejects_stale_configuration_status(client: TestClient, configured, expected):
    """A mismatched presence precondition rejects the update without changing AuthInfo."""
    computer = orm.Computer(
        label='stale-config', hostname='example.test', transport_type='core.ssh', scheduler_type='core.direct'
    ).store()
    if configured:
        computer.configure(username='existing')
    response = client.patch(
        f'/computers/{computer.uuid}/configuration',
        json={
            'data': {
                'type': 'computer-configuration',
                'id': computer.uuid,
                'meta': {'expected_configured': expected},
                'attributes': {'username': 'new'},
            }
        },
    )
    assert response.status_code == 409, response.text
    assert response.json()['errors'][0]['status'] == '409'
    assert computer.is_user_configured(orm.User.collection.get_default()) is configured
    if configured:
        assert computer.get_authinfo(orm.User.collection.get_default()).get_auth_params()['username'] == 'existing'


@pytest.mark.parametrize('expected', ['false', 0, None])
def test_configure_rejects_invalid_presence_precondition(client: TestClient, expected):
    computer = orm.Computer(
        label='invalid-precondition', hostname='example.test', transport_type='core.ssh', scheduler_type='core.direct'
    ).store()
    response = client.patch(
        f'/computers/{computer.uuid}/configuration',
        json={
            'data': {
                'type': 'computer-configuration',
                'id': computer.uuid,
                'meta': {'expected_configured': expected},
                'attributes': {'username': 'someone'},
            }
        },
    )
    assert response.status_code == 422
    assert not computer.is_user_configured(orm.User.collection.get_default())


@pytest.mark.parametrize('configured', [False, True])
def test_configure_accepts_matching_configuration_status(client: TestClient, configured):
    computer = orm.Computer(
        label='matching-config', hostname='example.test', transport_type='core.ssh', scheduler_type='core.direct'
    ).store()
    if configured:
        computer.configure(username='old', timeout=45, proxy_jump='old', key_filename='/existing/private-key')
    response = client.patch(
        f'/computers/{computer.uuid}/configuration',
        json={
            'data': {
                'type': 'computer-configuration',
                'id': computer.uuid,
                'meta': {'expected_configured': configured},
                'attributes': {
                    'username': 'new',
                    'port': 2222,
                    'proxy_jump': '',
                    'proxy_command': '',
                    'safe_interval': 2.5,
                    'key_policy': 'RejectPolicy',
                    'load_system_host_keys': True,
                },
            }
        },
    )
    assert response.status_code == 200, response.text
    options = computer.get_authinfo(orm.User.collection.get_default()).get_auth_params()
    assert options['username'] == 'new'
    assert options['port'] == 2222
    assert options['safe_interval'] == 2.5
    assert options['proxy_jump'] == ''
    assert options['key_policy'] == 'RejectPolicy'
    assert options['load_system_host_keys'] is True
    if configured:
        assert options['timeout'] == 45
        assert options['key_filename'] == '/existing/private-key'


@pytest.mark.parametrize(
    ('name', 'value'),
    [
        ('proxy_jump', 'alice@jump.example:2222,bob@second.example'),
        ('proxy_command', 'ssh -q -Y alice@ela.cscs.ch netcat daint.cscs.ch 22'),
        ('proxy_command', 'custom-proxy --connect daint.cscs.ch'),
    ],
)
def test_configure_persists_proxy_settings(client: TestClient, name, value):
    computer = orm.Computer(
        label='valid-proxy', hostname='example.test', transport_type='core.ssh', scheduler_type='core.direct'
    ).store()
    response = client.patch(
        f'/computers/{computer.uuid}/configuration',
        json={'data': {'type': 'computer-configuration', 'id': computer.uuid, 'attributes': {name: value}}},
    )
    assert response.status_code == 200, response.text
    assert computer.get_authinfo(orm.User.collection.get_default()).get_auth_params()[name] == value


@pytest.mark.parametrize(
    'options',
    [
        {'proxy_jump': '-bad'},
        {'proxy_jump': 'jump.example:99999'},
        {'proxy_jump': 'jump.example', 'proxy_command': 'proxy example.test'},
        {'proxy_command': 'secret\nHost *'},
        {'proxy_command': "'' --argument"},
        {'proxy_command': "proxy 'unfinished"},
    ],
)
def test_configure_rejects_invalid_proxy_settings(client: TestClient, options):
    computer = orm.Computer(
        label='invalid-proxy', hostname='example.test', transport_type='core.ssh', scheduler_type='core.direct'
    ).store()
    response = client.patch(
        f'/computers/{computer.uuid}/configuration',
        json={'data': {'type': 'computer-configuration', 'id': computer.uuid, 'attributes': options}},
    )
    assert response.status_code == 422, response.text
    assert 'secret' not in response.text
    assert not computer.is_user_configured(orm.User.collection.get_default())


def test_configure_validates_merged_proxy_settings(client: TestClient):
    computer = orm.Computer(
        label='merged-proxy', hostname='example.test', transport_type='core.ssh', scheduler_type='core.direct'
    ).store()
    computer.configure(proxy_jump='jump.example')
    url = f'/computers/{computer.uuid}/configuration'
    resource = {'type': 'computer-configuration', 'id': computer.uuid}
    response = client.patch(url, json={'data': {**resource, 'attributes': {'proxy_command': 'custom-proxy host'}}})
    assert response.status_code == 422, response.text
    response = client.patch(
        url, json={'data': {**resource, 'attributes': {'proxy_jump': '', 'proxy_command': 'custom-proxy host'}}}
    )
    assert response.status_code == 200, response.text


def test_configure_computer_unavailable_read_only(read_only_app):
    """A read-only API never mounts the configuration write route."""
    computer = orm.Computer(
        label='readonly-configure',
        hostname='localhost',
        transport_type='core.local',
        scheduler_type='core.direct',
    ).store()
    with TestClient(read_only_app) as readonly_client:
        response = readonly_client.patch(
            f'/computers/{computer.uuid}/configuration',
            json={'data': {'type': 'computer-configuration', 'id': computer.uuid, 'attributes': {}}},
        )
    assert response.status_code == 405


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
