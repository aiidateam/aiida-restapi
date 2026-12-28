import json
import os
import socket
import subprocess
import sys
import time
from types import SimpleNamespace

import httpx
import pytest
from click.testing import CliRunner

from aiida_restapi.cli.main import cli
from aiida_restapi.config import load_config


@pytest.mark.parametrize(
    ('options', 'expected'),
    [
        ([], 'http://127.0.0.1:8000/v0'),
        (['--host', '0.0.0.0', '--port', '8123'], 'http://127.0.0.1:8123/v0'),
        (['--host', '::1'], 'http://[::1]:8000/v0'),
        (['--port', '0'], '127.0.0.1 (port assigned on startup; API path: /v0)'),
        (['--root-path', '/proxy'], 'http://127.0.0.1:8000/v0 (proxied on /proxy)'),
        (
            ['--root-path', '/proxy', '--port', '0'],
            '127.0.0.1 (port assigned on startup; API path: /v0) (proxied on /proxy)',
        ),
    ],
)
def test_start_reports_api_location(options, expected, aiida_profile):
    env = os.environ.copy()
    for key in ('AIIDA_RESTAPI_CONFIG', 'AIIDA_RESTAPI_PROFILE', 'AIIDA_RESTAPI_ROOT_PATH', 'AIIDA_RESTAPI_READ_ONLY'):
        env.pop(key, None)
    result = subprocess.run(
        [
            sys.executable,
            '-c',
            'import aiida_restapi.cli.main as main; main.run_server = lambda **kwargs: None; main.cli()',
            'start',
            *options,
        ],
        env=env,
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )

    assert result.returncode == 0, result.stderr
    assert result.stderr.strip() == f'INFO:     Serving `{aiida_profile.name}` profile (read-write) on {expected}'


def test_start_accepts_explicit_profile(monkeypatch):
    loaded_profiles = []
    worker_configs = []
    for key in ('AIIDA_RESTAPI_PROFILE', 'AIIDA_RESTAPI_ROOT_PATH', 'AIIDA_RESTAPI_READ_ONLY'):
        monkeypatch.setenv(key, 'placeholder')
        monkeypatch.delenv(key, raising=False)

    def load_profile(profile):
        loaded_profiles.append(profile)
        return SimpleNamespace(name=profile)

    monkeypatch.setattr('aiida_restapi.cli.main.load_profile', load_profile)

    def run_server(*args, **kwargs):
        worker_configs.append((load_config(), kwargs))

    monkeypatch.setattr('aiida_restapi.cli.main.run_server', run_server)
    result = CliRunner().invoke(cli, ['start', '--profile', 'production', '--port', '8123'])

    assert result.exit_code == 0, result.output
    assert loaded_profiles == ['production']
    assert 'Serving `production` profile (read-write)' in result.stderr
    assert worker_configs[0][0].profile == 'production'
    assert worker_configs[0][1]['port'] == 8123


def test_cli_overrides_file_and_environment_for_worker(tmp_path, monkeypatch, aiida_profile):
    config_file = tmp_path / 'config.json'
    config_file.write_text(json.dumps({'root_path': '/file', 'read_only': True}), encoding='utf8')
    monkeypatch.setenv('AIIDA_RESTAPI_CONFIG', str(config_file))
    monkeypatch.setenv('AIIDA_RESTAPI_ROOT_PATH', '/environment')
    monkeypatch.setenv('AIIDA_RESTAPI_READ_ONLY', '1')
    monkeypatch.setenv('AIIDA_RESTAPI_PROFILE', 'placeholder')
    monkeypatch.delenv('AIIDA_RESTAPI_PROFILE')
    worker_configs = []

    def run_server(*args, **kwargs):
        worker_configs.append((load_config(), kwargs))

    monkeypatch.setattr('aiida_restapi.cli.main.run_server', run_server)
    result = CliRunner().invoke(cli, ['start', '--root-path', '/cli', '--read-write', '--watch'])

    assert result.exit_code == 0, result.output
    worker_config, uvicorn_options = worker_configs[0]
    assert worker_config.root_path == uvicorn_options['root_path'] == '/cli'
    assert worker_config.read_only is False
    assert worker_config.profile == aiida_profile.name
    assert uvicorn_options['watch'] is True
    assert f'Serving `{aiida_profile.name}` profile (read-write) on http://127.0.0.1:8000/v0 (proxied on /cli)' in (
        result.stderr
    )


def test_cli_uses_file_settings_when_options_are_omitted(tmp_path, monkeypatch):
    config_file = tmp_path / 'config.json'
    config_file.write_text(
        json.dumps({'root_path': '/file', 'read_only': True, 'profile': 'file-profile'}), encoding='utf8'
    )
    monkeypatch.setenv('AIIDA_RESTAPI_CONFIG', str(config_file))
    for key in ('AIIDA_RESTAPI_PROFILE', 'AIIDA_RESTAPI_ROOT_PATH', 'AIIDA_RESTAPI_READ_ONLY'):
        monkeypatch.setenv(key, 'placeholder')
        monkeypatch.delenv(key)
    loaded_profiles = []
    worker_configs = []

    def load_profile(profile):
        loaded_profiles.append(profile)
        return SimpleNamespace(name=profile)

    monkeypatch.setattr('aiida_restapi.cli.main.load_profile', load_profile)

    def run_server(*args, **kwargs):
        worker_configs.append((load_config(), kwargs))

    monkeypatch.setattr('aiida_restapi.cli.main.run_server', run_server)
    result = CliRunner().invoke(cli, ['start'])

    assert result.exit_code == 0, result.output
    assert 'Serving `file-profile` profile (read-only) on http://127.0.0.1:8000/v0 (proxied on /file)' in result.stderr
    worker_config, uvicorn_options = worker_configs[0]
    assert loaded_profiles == ['file-profile']
    assert worker_config.profile == 'file-profile'
    assert worker_config.read_only is True
    assert worker_config.root_path == uvicorn_options['root_path'] == '/file'


@pytest.mark.parametrize(('watch', 'workers'), [(True, '1'), (False, '2')])
def test_watch_and_multiworker_preserve_uvicorn_supervision(monkeypatch, aiida_profile, watch, workers):
    from aiida_restapi.cli.server import run_server

    calls = []
    monkeypatch.setenv('WEB_CONCURRENCY', workers)
    monkeypatch.setattr('uvicorn.run', lambda app, **kwargs: calls.append((app, kwargs)))
    run_server(root_path='/proxy', host='127.0.0.1', port=8123, watch=watch)

    app, options = calls[0]
    assert app == 'aiida_restapi.main:create_app'
    assert options == {
        'root_path': '/proxy',
        'host': '127.0.0.1',
        'port': 8123,
        'reload': watch,
        'reload_dirs': ['aiida_restapi'],
        'factory': True,
    }


def test_restart_reloads_installed_router_plugins(tmp_path, aiida_profile):
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        port = sock.getsockname()[1]

    env = os.environ.copy()
    env['PYTHONPATH'] = os.pathsep.join((str(tmp_path), env.get('PYTHONPATH', '')))
    env['AIIDA_RESTAPI_READ_ONLY'] = '0'
    env['WEB_CONCURRENCY'] = '1'
    base_url = f'http://127.0.0.1:{port}'
    plugin_url = f'{base_url}/v0/profiles/{aiida_profile.uuid}/plugins/restart_test/status'
    logfile = tmp_path / 'server.log'

    with logfile.open('w+', encoding='utf8') as log:
        process = subprocess.Popen(
            [
                sys.executable,
                '-c',
                'from aiida_restapi.cli.main import cli; cli()',
                'start',
                '--host',
                '127.0.0.1',
                '--port',
                str(port),
                '--profile',
                aiida_profile.name,
                '--read-write',
            ],
            env=env,
            stdout=log,
            stderr=subprocess.STDOUT,
        )
        try:
            with httpx.Client(timeout=1.0, trust_env=False) as client:

                def wait_for_status(url, expected_status, previous_instance_id=None):
                    deadline = time.monotonic() + 30
                    while time.monotonic() < deadline and process.poll() is None:
                        try:
                            response = client.get(url)
                            if response.status_code == expected_status and (
                                previous_instance_id is None or response.json()['instance_id'] != previous_instance_id
                            ):
                                return response
                        except httpx.TransportError:
                            pass
                        time.sleep(0.1)
                    log.flush()
                    pytest.fail(f'Server did not become ready: {logfile.read_text(encoding="utf8")}')

                info_url = f'{base_url}/v0/server/info'
                instance_id = wait_for_status(info_url, 200).json()['instance_id']
                assert client.get(plugin_url).status_code == 404

                (tmp_path / 'restart_test_plugin.py').write_text(
                    'from fastapi import APIRouter\n'
                    'from aiida_restapi.plugins import PluginRouter\n'
                    'router = APIRouter()\n'
                    '@router.get("/status")\n'
                    'def status(): return {"loaded": True}\n'
                    'plugin = PluginRouter(read_router=router)\n',
                    encoding='utf8',
                )
                metadata = tmp_path / 'restart_test_plugin-1.0.dist-info'
                metadata.mkdir()
                (metadata / 'METADATA').write_text('Name: restart-test-plugin\nVersion: 1.0\n', encoding='utf8')
                (metadata / 'entry_points.txt').write_text(
                    '[aiida.server.routers]\nrestart_test = restart_test_plugin:plugin\n', encoding='utf8'
                )

                response = client.post(f'{base_url}/v0/server/restart')
                assert response.status_code == 202
                assert response.content == b''
                new_instance_id = wait_for_status(info_url, 200, instance_id).json()['instance_id']
                assert client.get(info_url).json()['instance_id'] == new_instance_id
                assert wait_for_status(plugin_url, 200).json() == {'loaded': True}
        finally:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=10)
