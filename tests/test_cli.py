import json
import os
import subprocess
import sys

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
        (['--root-path', '/proxy'], '127.0.0.1:8000 (API path behind proxy: /proxy/v0)'),
    ],
)
def test_start_reports_api_location(options, expected):
    env = os.environ.copy()
    for key in ('AIIDA_RESTAPI_CONFIG', 'AIIDA_RESTAPI_PROFILE', 'AIIDA_RESTAPI_ROOT_PATH', 'AIIDA_RESTAPI_READ_ONLY'):
        env.pop(key, None)
    result = subprocess.run(
        [
            sys.executable,
            '-c',
            'import uvicorn; uvicorn.run = lambda *args, **kwargs: None; from aiida_restapi.cli.main import cli; cli()',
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
    assert result.stderr.strip() == f'INFO:     Starting REST API (read_only=False, watch=False) on {expected}'


def test_start_accepts_explicit_profile(monkeypatch):
    loaded_profiles = []
    worker_configs = []
    for key in ('AIIDA_RESTAPI_PROFILE', 'AIIDA_RESTAPI_ROOT_PATH', 'AIIDA_RESTAPI_READ_ONLY'):
        monkeypatch.setenv(key, 'placeholder')
        monkeypatch.delenv(key, raising=False)

    def load_profile(profile):
        loaded_profiles.append(profile)

    monkeypatch.setattr('aiida.load_profile', load_profile)

    def run_server(*args, **kwargs):
        worker_configs.append((load_config(), kwargs))

    monkeypatch.setattr('uvicorn.run', run_server)
    result = CliRunner().invoke(cli, ['start', '--profile', 'production', '--port', '8123'])

    assert result.exit_code == 0, result.output
    assert loaded_profiles == ['production']
    assert worker_configs[0][0].profile == 'production'
    assert worker_configs[0][1]['port'] == 8123


def test_cli_overrides_file_and_environment_for_worker(tmp_path, monkeypatch):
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

    monkeypatch.setattr('uvicorn.run', run_server)
    result = CliRunner().invoke(cli, ['start', '--root-path', '/cli', '--read-write', '--watch'])

    assert result.exit_code == 0, result.output
    worker_config, uvicorn_options = worker_configs[0]
    assert worker_config.root_path == uvicorn_options['root_path'] == '/cli'
    assert worker_config.read_only is False
    assert uvicorn_options['reload'] is True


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
    monkeypatch.setattr('aiida.load_profile', loaded_profiles.append)

    def run_server(*args, **kwargs):
        worker_configs.append((load_config(), kwargs))

    monkeypatch.setattr('uvicorn.run', run_server)
    result = CliRunner().invoke(cli, ['start'])

    assert result.exit_code == 0, result.output
    worker_config, uvicorn_options = worker_configs[0]
    assert loaded_profiles == ['file-profile']
    assert worker_config.profile == 'file-profile'
    assert worker_config.read_only is True
    assert worker_config.root_path == uvicorn_options['root_path'] == '/file'
