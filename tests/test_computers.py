"""Test the /computers endpoint"""

from __future__ import annotations

import pytest
import yaml
from aiida import orm
from aiida.manage import get_manager
from fastapi import Request
from fastapi.exceptions import RequestValidationError
from fastapi.testclient import TestClient
from httpx import AsyncClient

from aiida_restapi.routers.computers import handle_request_validation_errors
from aiida_restapi.services import diagnostics
from aiida_restapi.services.computer import ComputerService
from aiida_restapi.services.user import UserService

computer_test = ComputerService()


def test_validation_error_handler_ignores_request_without_route():
    request = Request({'type': 'http', 'headers': []})

    assert handle_request_validation_errors(request, RequestValidationError([])) is None


@pytest.mark.anyio
async def test_computer_diagnostics_releases_session_before_await(async_client: AsyncClient, monkeypatch):
    computer = orm.Computer(
        label='diagnostic-session',
        hostname='localhost',
        transport_type='core.local',
        scheduler_type='core.direct',
    ).store()
    computer.configure()
    identifier = computer.uuid
    session = get_manager().get_profile_storage().get_session()
    pool = session.get_bind().pool
    session.close()

    async def diagnostics_without_connection(*_args):
        assert pool.checkedout() == 0
        return {'status': 'completed', 'checks': [], 'cleanup': 'not_needed'}

    monkeypatch.setattr(diagnostics, 'run_diagnostics', diagnostics_without_connection)
    try:
        response = await async_client.post(f'/computers/{identifier}/test')
        assert response.status_code == 200
        assert pool.checkedout() == 0
    finally:
        session.close()


def test_computer_test_runs_local_checks_and_cleans_up(client: TestClient, tmp_path):
    """Run the real local transport and scheduler checks without leaving probe files."""
    workdir = tmp_path / 'workdir'
    computer = orm.Computer(
        label='test-local-diagnostics',
        hostname='localhost',
        workdir=str(workdir),
        transport_type='core.local',
        scheduler_type='core.direct',
    ).store()
    computer.configure()
    response = client.post(f'/computers/{computer.uuid}/test')
    assert response.status_code == 200, response.text
    result = response.json()['data']['attributes']
    assert result['status'] == 'completed'
    assert {check['name']: check['status'] for check in result['checks']} == {
        'connection': 'passed',
        'shell': 'passed',
        'scheduler': 'passed',
        'username': 'passed',
        'workdir': 'passed',
        'cleanup': 'passed',
    }
    assert result['cleanup'] == 'complete'
    assert list(workdir.iterdir()) == []


def test_computer_test_reports_workdir_failure(client: TestClient, tmp_path):
    """A failed work-directory check is not reported as a successful test."""
    parent = tmp_path / 'file'
    parent.write_text('not a directory', encoding='utf-8')
    computer = orm.Computer(
        label='test-bad-workdir',
        hostname='localhost',
        workdir=str(parent / 'workdir'),
        transport_type='core.local',
        scheduler_type='core.direct',
    ).store()
    computer.configure()
    response = client.post(f'/computers/{computer.uuid}/test')
    assert response.status_code == 200, response.text
    checks = {check['name']: check for check in response.json()['data']['attributes']['checks']}
    assert checks['workdir']['status'] == 'failed'
    assert str(tmp_path) not in response.text


def test_computer_test_rejects_unsafe_ssh_configuration(client: TestClient):
    """Existing permissive host-key policies must not be used by diagnostics."""
    computer = orm.Computer(
        label='unsafe-test',
        hostname='example.test',
        transport_type='core.ssh',
        scheduler_type='core.direct',
    ).store()
    computer.configure(key_policy='AutoAddPolicy')
    response = client.post(f'/computers/{computer.uuid}/test')
    assert response.status_code == 422


def test_computer_test_accepts_proxy_command(client: TestClient, monkeypatch):
    """Diagnostics accept proxy settings without running a real remote command."""
    computer = orm.Computer(
        label='proxy-test', hostname='example.test', transport_type='core.ssh', scheduler_type='core.direct'
    ).store()
    computer.configure(proxy_command='custom-proxy example.test')

    async def fake_diagnostics(*_args):
        return {'status': 'completed', 'checks': [], 'cleanup': 'not_needed'}

    monkeypatch.setattr(diagnostics, 'run_diagnostics', fake_diagnostics)
    response = client.post(f'/computers/{computer.uuid}/test')
    assert response.status_code == 200, response.text


def test_computer_diagnostics_opens_configured_proxy(client: TestClient, tmp_path):
    """The diagnostic worker uses the configured proxy when opening the transport."""
    import shlex
    import sys

    marker = tmp_path / 'proxy-started'
    command = shlex.join(
        [sys.executable, '-c', 'from pathlib import Path; import sys; Path(sys.argv[1]).touch()', str(marker)]
    )
    computer = orm.Computer(
        label='proxy-worker', hostname='example.test', transport_type='core.ssh', scheduler_type='core.direct'
    ).store()
    computer.configure(username='someone', proxy_command=command, timeout=2)
    result = computer_test.check_computer(computer, tmp_path)
    assert marker.exists()
    assert result['checks'][0]['status'] == 'failed'


def test_computer_test_reports_timeout(client: TestClient, monkeypatch, tmp_path):
    """Interrupted diagnostics cannot claim cleanup succeeded."""
    from functools import partial
    from tempfile import TemporaryDirectory

    computer = orm.Computer(
        label='timeout-test',
        hostname='localhost',
        transport_type='core.local',
        scheduler_type='core.direct',
    ).store()
    computer.configure()
    monkeypatch.setattr(diagnostics, 'TEST_TIMEOUT_SECONDS', 0)
    monkeypatch.setattr(diagnostics.tempfile, 'TemporaryDirectory', partial(TemporaryDirectory, dir=tmp_path))
    response = client.post(f'/computers/{computer.uuid}/test')
    assert response.status_code == 200
    assert response.json()['data']['attributes'] == {'status': 'timed_out', 'checks': [], 'cleanup': 'unknown'}
    assert list(tmp_path.iterdir()) == []


def test_computer_test_terminates_worker_descendants():
    """A timed-out local scheduler command must not keep running as a worker child."""
    import subprocess
    import sys

    import psutil

    script = (
        'import subprocess, sys, time; '
        'child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"]); '
        'print(child.pid, flush=True); time.sleep(60)'
    )
    with subprocess.Popen([sys.executable, '-c', script], stdout=subprocess.PIPE, text=True) as worker:
        assert worker.stdout is not None
        child = psutil.Process(int(worker.stdout.readline()))
        try:
            diagnostics._terminate_tree(worker.pid)
            worker.wait(timeout=5)
            _, alive = psutil.wait_procs([child], timeout=5)
            assert not alive or all(process.status() == psutil.STATUS_ZOMBIE for process in alive)
        finally:
            if child.is_running() and child.status() != psutil.STATUS_ZOMBIE:
                child.kill()
            if worker.poll() is None:
                worker.kill()


def test_computer_test_terminates_known_children_if_worker_already_exited(monkeypatch):
    """A worker exiting between discovery and termination must not skip its children."""
    from unittest.mock import Mock

    import psutil

    child = Mock()
    worker = Mock()
    worker.children.return_value = [child]
    worker.kill.side_effect = psutil.NoSuchProcess(1)
    monkeypatch.setattr(diagnostics.psutil, 'Process', lambda pid: worker)
    diagnostics._terminate_tree(1)
    child.kill.assert_called_once_with()


def test_computer_test_rejects_excess_concurrency(client: TestClient):
    """Diagnostics are rejected rather than queued without bound."""
    computer = orm.Computer(
        label='capacity-test',
        hostname='localhost',
        transport_type='core.local',
        scheduler_type='core.direct',
    ).store()
    computer.configure()
    with diagnostics._slots, diagnostics._slots:
        response = client.post(f'/computers/{computer.uuid}/test')
    assert response.status_code == 503
    assert response.json()['errors'][0]['status'] == '503'


def test_default_user_routes_ignore_detached_cached_user(client: TestClient, monkeypatch, tmp_path):
    """Computer operations use a fresh user even when AiiDA's cached user is detached."""
    from aiida.orm.users import UserCollection

    computer = orm.Computer(
        label='detached-user-test',
        hostname='localhost',
        workdir=str(tmp_path / 'workdir'),
        transport_type='core.local',
        scheduler_type='core.direct',
    ).store()
    computer.configure()

    class DetachedUser:
        @property
        def pk(self):
            raise RuntimeError('Cached user is detached')

    monkeypatch.setattr(UserCollection, 'get_default', lambda self: DetachedUser())
    assert client.get('/users/default').status_code == 200
    assert client.get(f'/computers/{computer.uuid}/configuration').status_code == 200
    response = client.patch(
        f'/computers/{computer.uuid}/configuration',
        json={'data': {'type': 'computer-configuration', 'id': computer.uuid, 'attributes': {'safe_interval': 2.0}}},
    )
    assert response.status_code == 200
    assert client.post(f'/computers/{computer.uuid}/test').status_code == 200


def test_computer_test_reports_cleanup_failure(monkeypatch, tmp_path):
    """Cleanup failures are separate from an otherwise successful transfer."""
    from aiida.transports.plugins.local import LocalTransport

    computer = orm.Computer(
        label='cleanup-test',
        hostname='localhost',
        workdir=str(tmp_path / 'workdir'),
        transport_type='core.local',
        scheduler_type='core.direct',
    ).store()
    computer.configure()

    def fail_remove(*args, **kwargs):
        raise OSError('Sensitive remote details')

    monkeypatch.setattr(LocalTransport, 'remove', fail_remove)
    result = computer_test.check_computer(computer, tmp_path)
    checks = {check['name']: check for check in result['checks']}
    assert checks['workdir']['status'] == 'passed'
    assert checks['cleanup']['status'] == 'failed'
    assert result['cleanup'] == 'failed'
    assert 'Sensitive' not in str(result)


def test_computer_test_skips_workdir_when_username_is_unavailable(monkeypatch, tmp_path):
    """Do not create a work directory using an invalid remote username."""
    from aiida.transports.plugins.local import LocalTransport

    workdir = tmp_path / 'workdir'
    computer = orm.Computer(
        label='missing-username-test',
        hostname='localhost',
        workdir=str(workdir),
        transport_type='core.local',
        scheduler_type='core.direct',
    ).store()
    computer.configure()
    monkeypatch.setattr(LocalTransport, 'whoami', lambda self: '')
    result = computer_test.check_computer(computer, tmp_path)
    checks = {check['name']: check['status'] for check in result['checks']}
    assert checks['username'] == 'failed'
    assert checks['workdir'] == 'skipped'
    assert not workdir.exists()


def test_computer_test_unavailable_read_only(read_only_app):
    """Testing creates remote files and cannot be invoked in read-only mode."""
    with TestClient(read_only_app) as readonly_client:
        response = readonly_client.post('/computers/1/test')
    assert response.status_code == 404


def test_get_computer_schema(client: TestClient):
    """Test retrieving the computer schema."""
    response = client.get('/v0/computers/schema')
    assert response.status_code == 200
    result = response.json()
    assert 'properties' in result
    assert sorted(result['properties'].keys()) == sorted(orm.Computer.fields.keys())


def test_get_computer_projections(client: TestClient):
    """Test get projections for computer."""
    response = client.get('/v0/computers/projections')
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
    assert orm.load_computer(attributes['uuid']).pk == int(response.json()['data']['id'])


def test_create_computer_with_job_settings(client: TestClient):
    """Computer creation preserves job configuration through the REST contract."""
    response = client.post(
        '/computers',
        json={
            'label': 'job-settings',
            'description': 'A test Computer',
            'hostname': 'localhost',
            'transport_type': 'core.local',
            'scheduler_type': 'core.direct',
            'metadata': {
                'workdir': '/tmp/{username}/aiida',
                'shebang': '#!/bin/sh',
                'mpirun_command': ['mpirun', '-np', '{tot_num_mpiprocs}'],
                'default_mpiprocs_per_machine': 8,
                'default_memory_per_machine': 1024,
                'prepend_text': 'module load mpi',
                'append_text': 'echo finished',
                'use_double_quotes': True,
            },
        },
    )
    assert response.status_code == 200, response.text
    computer = orm.load_computer(response.json()['data']['attributes']['uuid'])
    assert computer.description == 'A test Computer'
    assert computer.get_workdir() == '/tmp/{username}/aiida'
    assert computer.get_shebang() == '#!/bin/sh'
    assert computer.get_mpirun_command() == ['mpirun', '-np', '{tot_num_mpiprocs}']
    assert computer.get_default_mpiprocs_per_machine() == 8
    assert computer.get_default_memory_per_machine() == 1024
    assert computer.get_prepend_text() == 'module load mpi'
    assert computer.get_append_text() == 'echo finished'
    assert computer.get_use_double_quotes() is True


@pytest.fixture
def operation_computer():
    """Create a configured computer for management operations."""
    computer = orm.Computer(
        label='operation-computer',
        hostname='localhost',
        description='Original description',
        transport_type='core.local',
        scheduler_type='core.direct',
        workdir='/tmp/{username}/work',
    ).store()
    computer.set_default_mpiprocs_per_machine(4)
    computer.configure(safe_interval=3.0)
    return computer


def test_export_computer_setup(operation_computer: orm.Computer, read_only_app):
    """Setup export is CLI-compatible, excludes authentication, and works read-only."""
    with TestClient(read_only_app) as readonly_client:
        response = readonly_client.get(f'/computers/{operation_computer.uuid}/export/setup')
    assert response.status_code == 200
    assert response.headers['content-type'].startswith('application/yaml')
    assert 'attachment' in response.headers['content-disposition']
    setup = yaml.safe_load(response.content)
    assert setup['label'] == operation_computer.label
    assert setup['transport'] == 'core.local'
    assert setup['work_dir'] == '/tmp/{username}/work'
    assert setup['mpiprocs_per_machine'] == 4
    assert 'safe_interval' not in response.text


def test_enable_disable_for_selected_user(client: TestClient, operation_computer: orm.Computer):
    """Enabling and disabling affect only the chosen existing configuration."""
    default_user = orm.User.collection.get_default()
    other_user = orm.User(email='other-operations@example.org').store()
    other_authinfo = operation_computer.configure(user=other_user)
    url = f'/computers/{operation_computer.uuid}'

    response = client.post(f'{url}/disable', params={'user': other_user.pk})
    assert response.status_code == 204
    assert not other_authinfo.enabled
    assert operation_computer.get_authinfo(default_user).enabled
    assert client.post(f'{url}/disable', params={'user': other_user.pk}).status_code == 204
    assert client.post(f'{url}/enable', params={'user': other_user.pk}).status_code == 204
    assert other_authinfo.enabled
    assert client.post(f'{url}/disable').status_code == 204
    assert not operation_computer.get_authinfo(default_user).enabled
    assert other_authinfo.enabled

    unconfigured = orm.User(email='unconfigured@example.org').store()
    response = client.post(f'{url}/enable', params={'user': unconfigured.pk})
    assert response.status_code == 404
    assert response.json()['errors'][0]['status'] == '404'
    assert other_authinfo.enabled


def test_duplicate_computer_setup_without_authentication(client: TestClient, operation_computer: orm.Computer):
    """A duplicate applies overrides but does not copy user authentication."""
    response = client.post(
        f'/computers/{operation_computer.uuid}/duplicate',
        json={'label': 'duplicate-computer', 'hostname': 'otherhost', 'mpiprocs_per_machine': 8},
    )
    assert response.status_code == 200, response.text
    duplicate = orm.load_computer(response.json()['data']['attributes']['uuid'])
    assert duplicate.uuid != operation_computer.uuid
    assert duplicate.hostname == 'otherhost'
    assert duplicate.description == 'Original description'
    assert duplicate.get_workdir() == '/tmp/{username}/work'
    assert duplicate.get_default_mpiprocs_per_machine() == 8
    assert not duplicate.is_configured
    assert operation_computer.hostname == 'localhost'

    conflict = client.post(f'/computers/{operation_computer.uuid}/duplicate', json={'label': 'duplicate-computer'})
    assert conflict.status_code == 409, conflict.text
    invalid = client.post(
        f'/computers/{operation_computer.uuid}/duplicate',
        json={'label': 'x', 'auth_params': {'password': 'sensitive-example'}},
    )
    assert invalid.status_code == 422
    assert 'sensitive-example' not in invalid.text


def test_update_computer_partial_and_invalid(client: TestClient, operation_computer: orm.Computer):
    """Partial updates support empty descriptions and reject invalid or conflicting changes."""
    url = f'/computers/{operation_computer.uuid}'
    response = client.patch(url, json={'description': ''})
    assert response.status_code == 200, response.text
    assert response.json()['data']['attributes']['description'] == ''
    assert operation_computer.label == 'operation-computer'
    assert client.patch(url, json={'label': '  '}).status_code == 422
    assert client.patch(url, json={'label': 'x' * 256}).status_code == 422
    assert client.patch(url, json={'hostname': 'unexpected'}).status_code == 422
    assert client.patch(url, json={'description': None}).status_code == 422

    response = client.patch(url, json={'label': 'renamed', 'description': 'updated'})
    assert response.status_code == 200, response.text
    assert operation_computer.label == 'renamed'
    assert operation_computer.description == 'updated'

    other = orm.Computer(
        label='existing-computer', hostname='localhost', transport_type='core.local', scheduler_type='core.direct'
    ).store()
    response = client.patch(url, json={'label': other.label, 'description': 'must not be saved'})
    assert response.status_code == 409, response.text
    assert operation_computer.label == 'renamed'
    assert operation_computer.description == 'updated'


def test_delete_computer_preserves_associated_nodes(client: TestClient, operation_computer: orm.Computer):
    """A computer with an associated node cannot be deleted or delete provenance."""
    node = orm.CalcJobNode(computer=operation_computer).store()
    response = client.delete(f'/computers/{operation_computer.uuid}')
    assert response.status_code == 409
    assert orm.load_node(node.uuid).computer.uuid == operation_computer.uuid
    assert orm.load_computer(operation_computer.uuid).uuid == operation_computer.uuid


def test_delete_unreferenced_computer(client: TestClient, operation_computer: orm.Computer):
    """Deleting an unreferenced computer also removes its configuration."""
    identifier = operation_computer.uuid
    response = client.delete(f'/computers/{identifier}')
    assert response.status_code == 204
    assert not response.content
    assert client.get(f'/computers/{identifier}').status_code == 404


def test_delete_rejects_node_added_after_check(client: TestClient, operation_computer: orm.Computer, monkeypatch):
    """The database protects a node associated after the API's preliminary check."""
    collection_type = type(orm.Computer.collection)
    original_delete = collection_type.delete

    def add_node_then_delete(collection, pk):
        user = UserService().load_default_user()
        orm.CalcJobNode(computer=orm.load_computer(pk), user=user).store()
        original_delete(collection, pk)

    monkeypatch.setattr(collection_type, 'delete', add_node_then_delete)
    identifier = operation_computer.uuid
    response = client.delete(f'/computers/{identifier}')
    assert response.status_code == 422
    assert client.get(f'/computers/{identifier}').status_code == 200
    assert orm.load_computer(identifier).uuid == identifier
    assert orm.QueryBuilder().append(orm.CalcJobNode, filters={'computer': operation_computer.pk}).count() == 1


def test_computer_management_writes_unavailable_read_only(read_only_app, operation_computer: orm.Computer):
    """Read-only mode does not mount computer management writes."""
    url = f'/computers/{operation_computer.uuid}'
    with TestClient(read_only_app) as readonly_client:
        assert readonly_client.post(f'{url}/enable').status_code in (404, 405)
        assert readonly_client.post(f'{url}/disable').status_code in (404, 405)
        assert readonly_client.post(f'{url}/duplicate', json={'label': 'duplicate'}).status_code in (404, 405)
        assert readonly_client.patch(url, json={'description': 'changed'}).status_code == 405
        assert readonly_client.delete(url).status_code == 405
    assert operation_computer.description == 'Original description'
