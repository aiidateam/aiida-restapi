"""Tests for Code diagnostics."""

from pathlib import Path

import pytest
from aiida import orm
from fastapi.testclient import TestClient

from aiida_restapi.services import diagnostics


@pytest.mark.parametrize(
    ('case', 'expected'),
    [
        ('executable', {'status': 'passed'}),
        ('not_executable', {'status': 'failed', 'reason': 'not_executable'}),
        ('missing', {'status': 'failed', 'reason': 'not_file'}),
        ('relative', {'status': 'skipped', 'reason': 'relative_path'}),
    ],
)
def test_installed_code_executable(client: TestClient, tmp_path, case, expected):
    """Check executable access without running the configured program."""
    computer = orm.Computer(
        label=f'code-test-{case}',
        hostname='localhost',
        transport_type='core.local',
        scheduler_type='core.direct',
    ).store()
    computer.configure()
    marker = tmp_path / 'executed'
    path = tmp_path / "program ' ; echo unexpected"
    if case in {'executable', 'not_executable'}:
        path.write_text(f'#!/bin/sh\ntouch "{marker}"\n', encoding='utf-8')
        path.chmod(0o755 if case == 'executable' else 0o644)
    if case == 'relative':
        path = Path('program')
    code = orm.InstalledCode(computer=computer, filepath_executable=str(path)).store()

    response = client.post(f'/codes/{code.uuid}/test')
    assert response.status_code == 200, response.text
    assert response.json()['data'] == {'type': 'installed-code-test', 'id': code.uuid, 'attributes': expected}
    assert not marker.exists()


def test_installed_code_executable_rejects_other_nodes(client: TestClient):
    """Only InstalledCode nodes support executable checks."""
    node = orm.Int(1).store()
    response = client.post(f'/codes/{node.uuid}/test')
    assert response.status_code == 422


def test_installed_code_executable_accepts_proxy_command(client: TestClient, monkeypatch):
    """Code tests accept proxy settings without connecting to a remote host."""
    computer = orm.Computer(
        label='unsafe-code-test',
        hostname='example.test',
        transport_type='core.ssh',
        scheduler_type='core.direct',
    ).store()
    computer.configure(proxy_command='sensitive-example')
    code = orm.InstalledCode(computer=computer, filepath_executable='/bin/true').store()

    async def fake_diagnostics(*_args):
        return {'status': 'passed'}

    monkeypatch.setattr(diagnostics, 'run_diagnostics', fake_diagnostics)
    response = client.post(f'/codes/{code.uuid}/test')
    assert response.status_code == 200, response.text


def test_installed_code_executable_rejects_permissive_host_keys(client: TestClient):
    """Executable checks refuse SSH configurations that do not verify host keys."""
    computer = orm.Computer(
        label='permissive-code-test',
        hostname='example.test',
        transport_type='core.ssh',
        scheduler_type='core.direct',
    ).store()
    computer.configure(key_policy='AutoAddPolicy')
    code = orm.InstalledCode(computer=computer, filepath_executable='/bin/true').store()
    response = client.post(f'/codes/{code.uuid}/test')
    assert response.status_code == 422


def test_installed_code_executable_timeout(client: TestClient, monkeypatch):
    """A timed-out check must not report the Code as executable."""
    computer = orm.Computer(
        label='code-timeout',
        hostname='localhost',
        transport_type='core.local',
        scheduler_type='core.direct',
    ).store()
    computer.configure()
    code = orm.InstalledCode(computer=computer, filepath_executable='/bin/true').store()
    monkeypatch.setattr(diagnostics, 'TEST_TIMEOUT_SECONDS', 0)
    response = client.post(f'/codes/{code.uuid}/test')
    assert response.status_code == 200
    assert response.json()['data']['attributes'] == {'status': 'timed_out'}


def test_installed_code_executable_unavailable_read_only(read_only_app):
    """Executable checks open a transport and are not mounted read-only."""
    with TestClient(read_only_app) as readonly_client:
        response = readonly_client.post('/codes/1/test')
    assert response.status_code == 404
