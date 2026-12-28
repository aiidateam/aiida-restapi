"""Tests for Code operations."""

from io import BytesIO
from pathlib import Path
from zipfile import ZipFile

import pytest
import yaml
from aiida import orm
from aiida.cmdline.commands import cmd_code
from aiida.manage import get_manager
from click.testing import CliRunner
from fastapi.testclient import TestClient
from httpx import AsyncClient

from aiida_restapi.services import diagnostics


@pytest.fixture
def installed_code():
    computer = orm.Computer(
        label='code-operations',
        hostname='localhost',
        transport_type='core.local',
        scheduler_type='core.direct',
    ).store()
    code = orm.InstalledCode(
        computer=computer,
        filepath_executable='/bin/true',
        label='original',
        description='Original description',
        prepend_text='module load example',
    ).store()
    code.base.extras.set('custom', 'not copied')
    return code


@pytest.fixture
def portable_code(tmp_path):
    files = tmp_path / 'portable-files'
    files.mkdir()
    (files / 'run').write_text('portable executable', encoding='utf8')
    (files / 'data').mkdir()
    (files / 'data' / 'input').write_text('input data', encoding='utf8')
    return orm.PortableCode(filepath_files=files, filepath_executable='run', label='portable').store()


@pytest.fixture
def containerized_code(installed_code):
    return orm.ContainerizedCode(
        computer=installed_code.computer,
        filepath_executable='program',
        engine_command='singularity exec {image_name}',
        image_name='container.sif',
        label='container',
    ).store()


def test_duplicate_installed_code_with_overrides_and_hide_original(client, installed_code):
    response = client.post(
        f'/codes/{installed_code.uuid}/duplicate',
        json={
            'label': 'copy',
            'description': 'Changed',
            'filepath_executable': '/bin/echo',
            'hide_original': True,
        },
    )
    assert response.status_code == 200, response.text
    assert response.json()['data']['type'] == 'nodes'
    duplicate = orm.load_node(response.json()['data']['id'])
    assert type(duplicate) is orm.InstalledCode
    assert duplicate.uuid != installed_code.uuid
    assert duplicate.computer.uuid == installed_code.computer.uuid
    assert str(duplicate.filepath_executable) == '/bin/echo'
    assert duplicate.description == 'Changed'
    assert duplicate.prepend_text == 'module load example'
    assert duplicate.is_hidden is False
    assert duplicate.base.extras.get('custom', None) is None
    assert orm.load_node(installed_code.uuid).is_hidden is True


def test_duplicate_preserves_portable_files_and_container_settings(client, portable_code, containerized_code):
    for code, label in ((portable_code, 'portable-copy'), (containerized_code, 'container-copy')):
        response = client.post(f'/codes/{code.pk}/duplicate', json={'label': label})
        assert response.status_code == 200, response.text
        duplicate = orm.load_node(response.json()['data']['id'])
        assert type(duplicate) is type(code)
        if isinstance(duplicate, orm.PortableCode):
            assert duplicate.base.repository.get_object_content('data/input') == 'input data'
            assert str(duplicate.filepath_executable) == 'run'
        else:
            assert duplicate.engine_command == 'singularity exec {image_name}'
            assert duplicate.image_name == 'container.sif'


def test_duplicate_code_conflict_and_failure_do_not_hide_original(client, installed_code):
    response = client.post(
        f'/codes/{installed_code.uuid}/duplicate',
        json={'label': 'original', 'hide_original': True},
    )
    assert response.status_code == 409
    assert orm.load_node(installed_code.uuid).is_hidden is False

    response = client.post(
        f'/codes/{installed_code.uuid}/duplicate',
        json={'label': 'bad', 'engine_command': 'invalid', 'hide_original': True},
    )
    assert response.status_code == 422
    assert orm.load_node(installed_code.uuid).is_hidden is False


def test_invalid_portable_duplicate_does_not_hide_original_or_create_node(client, portable_code):
    response = client.post(
        f'/codes/{portable_code.uuid}/duplicate',
        json={'label': 'invalid-portable', 'filepath_executable': 'missing', 'hide_original': True},
    )
    assert response.status_code == 422
    assert orm.load_node(portable_code.uuid).is_hidden is False
    assert orm.QueryBuilder().append(orm.AbstractCode, filters={'label': 'invalid-portable'}).count() == 0


def test_duplicate_can_override_computer_by_uuid(client, installed_code):
    other = orm.Computer(
        label='code-operations-other',
        hostname='localhost',
        transport_type='core.local',
        scheduler_type='core.direct',
    ).store()
    response = client.post(
        f'/codes/{installed_code.uuid}/duplicate',
        json={'label': 'original', 'computer': other.uuid},
    )
    assert response.status_code == 200, response.text
    assert orm.load_node(response.json()['data']['id']).computer.uuid == other.uuid


def test_duplicate_of_hidden_code_is_visible(client, installed_code):
    installed_code.is_hidden = True
    response = client.post(f'/codes/{installed_code.uuid}/duplicate', json={'label': 'visible-copy'})
    assert response.status_code == 200, response.text
    assert orm.load_node(response.json()['data']['id']).is_hidden is False
    assert orm.load_node(installed_code.uuid).is_hidden is True


def test_duplicate_is_owned_by_profile_default_user(client, installed_code):
    owner = orm.User(email='other-code-owner@example.org').store()
    code = orm.InstalledCode(
        computer=installed_code.computer,
        filepath_executable='/bin/true',
        label='another-owner',
        user=owner,
    ).store()
    response = client.post(f'/codes/{code.uuid}/duplicate', json={'label': 'default-owner'})
    assert response.status_code == 200, response.text
    assert orm.load_node(response.json()['data']['id']).user.pk == orm.User.collection.get_default().pk


def test_hide_and_reveal_are_idempotent(client, installed_code):
    for operation, hidden in (('hide', True), ('hide', True), ('reveal', False), ('reveal', False)):
        response = client.post(f'/codes/{installed_code.pk}/{operation}')
        assert response.status_code == 204
        assert orm.load_node(installed_code.uuid).is_hidden is hidden


def test_export_installed_and_portable_codes_in_read_only_mode(
    read_only_app, installed_code, portable_code, download_directory, monkeypatch
):
    monkeypatch.chdir(download_directory)
    original_paths = set(download_directory.iterdir())
    with TestClient(read_only_app) as readonly_client:
        response = readonly_client.get(f'/codes/{installed_code.uuid}/export')
        assert response.status_code == 200, response.text
        assert response.headers['content-type'].startswith('application/yaml')
        setup = yaml.safe_load(response.content)
        assert setup['label'] == 'original'
        assert setup['computer'] == 'code-operations'
        assert setup['filepath_executable'] == '/bin/true'

        response = readonly_client.get(f'/codes/{portable_code.uuid}/export')
        assert response.status_code == 200, response.text
        assert response.headers['content-type'].startswith('application/zip')
        with ZipFile(BytesIO(response.content)) as archive:
            setup = yaml.safe_load(archive.read('code.yaml'))
            assert setup['label'] == 'portable'
            assert setup['filepath_files'] == 'files'
            assert setup['filepath_executable'] == 'run'
            assert archive.read('files/run') == b'portable executable'
            assert archive.read('files/data/input') == b'input data'
    assert set(download_directory.iterdir()) == original_paths


@pytest.mark.parametrize('kind', ['installed', 'portable', 'containerized'])
def test_exported_setup_imports_through_cli(client, request, tmp_path, monkeypatch, kind):
    code = request.getfixturevalue(f'{kind}_code')
    response = client.get(f'/codes/{code.uuid}/export')
    assert response.status_code == 200
    if kind == 'portable':
        with ZipFile(BytesIO(response.content)) as archive:
            for name in ('code.yaml', 'files/run', 'files/data/input'):
                path = tmp_path / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(archive.read(name))
    else:
        (tmp_path / 'code.yaml').write_bytes(response.content)
    monkeypatch.chdir(tmp_path)
    options = [f'core.code.{kind}', '--non-interactive', '--config', 'code.yaml', '--label', f'{kind}-imported']
    if kind == 'portable':
        options.extend(['--filepath-files', str(tmp_path / 'files')])
    result = CliRunner().invoke(
        cmd_code.code_create,
        options,
    )
    assert result.exit_code == 0, result.output
    imported = orm.load_code(f'{kind}-imported')
    assert type(imported) is type(code)
    assert imported.base.attributes.all == code.base.attributes.all
    if kind == 'portable':
        assert imported.base.repository.get_object_content('data/input') == 'input data'


def test_code_operations_reject_non_codes_and_read_only_writes(client, read_only_app, installed_code):
    node = orm.Int(1).store()
    assert client.get(f'/codes/{node.uuid}/export').status_code == 422
    for operation in ('hide', 'reveal', 'duplicate'):
        assert client.post(f'/codes/{node.uuid}/{operation}', json={'label': 'copy'}).status_code == 422
        with TestClient(read_only_app) as readonly_client:
            response = readonly_client.post(f'/codes/{installed_code.uuid}/{operation}', json={'label': 'copy'})
            assert response.status_code in (404, 405)


def test_code_operations_check_profile_and_missing_nodes(client, installed_code):
    unavailable_profile = '00000000000000000000000000000000'
    prefix = f'/v0/profiles/{unavailable_profile}/codes/{installed_code.uuid}'
    assert client.get(f'{prefix}/export').status_code == 409
    for operation in ('hide', 'reveal', 'duplicate'):
        assert client.post(f'{prefix}/{operation}', json={'label': 'copy'}).status_code == 409
    assert orm.load_node(installed_code.uuid).is_hidden is False
    assert client.get('/codes/999999999/export').status_code == 404
    assert client.post('/codes/999999999/hide').status_code == 404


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


@pytest.mark.anyio
async def test_code_diagnostics_releases_session_before_await(async_client: AsyncClient, monkeypatch, installed_code):
    installed_code.computer.configure()
    identifier = installed_code.uuid
    session = get_manager().get_profile_storage().get_session()
    pool = session.get_bind().pool
    session.close()

    async def diagnostics_without_connection(*_args):
        assert pool.checkedout() == 0
        return {'status': 'passed'}

    monkeypatch.setattr(diagnostics, 'run_diagnostics', diagnostics_without_connection)
    try:
        response = await async_client.post(f'/codes/{identifier}/test')
        assert response.status_code == 200
        assert pool.checkedout() == 0
    finally:
        session.close()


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
