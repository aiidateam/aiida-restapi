"""Tests for machine-local REST API configuration."""

import gzip
import json

import pytest
from fastapi import Response
from fastapi.responses import StreamingResponse
from fastapi.testclient import TestClient

from aiida_restapi.config import (
    API_CONFIG_ENV_VAR,
    DEFAULT_CORS_ALLOW_ORIGIN_REGEX,
    ApiConfig,
    load_config,
)
from aiida_restapi.main import create_app


def test_load_config_defaults(monkeypatch):
    monkeypatch.delenv(API_CONFIG_ENV_VAR, raising=False)

    config = load_config()

    assert config.cors.allow_origins == []
    assert config.cors.allow_origin_regex == DEFAULT_CORS_ALLOW_ORIGIN_REGEX
    assert config.compression.gzip.enabled is True
    assert config.compression.gzip.minimum_size == 500
    assert config.compression.gzip.compresslevel == 6


def test_load_config_from_env_path(tmp_path, monkeypatch):
    config_path = tmp_path / 'restapi.json'
    config_path.write_text(
        json.dumps(
            {
                'cors': {
                    'allow_origins': ['https://example.org'],
                    'allow_origin_regex': r'https://.*\.example\.net',
                },
                'compression': {
                    'gzip': {
                        'enabled': False,
                        'minimum_size': 1024,
                        'compresslevel': 4,
                    }
                },
            }
        ),
        encoding='utf8',
    )
    monkeypatch.setenv(API_CONFIG_ENV_VAR, str(config_path))

    config = load_config()

    assert config.cors.allow_origins == ['https://example.org']
    assert config.cors.allow_origin_regex == r'https://.*\.example\.net'
    assert config.compression.gzip.enabled is False
    assert config.compression.gzip.minimum_size == 1024
    assert config.compression.gzip.compresslevel == 4


@pytest.mark.parametrize(
    ('minimum_size', 'compresslevel'),
    [(-1, 6), (500, -1), (500, 10)],
)
def test_load_config_rejects_invalid_compression_settings(
    minimum_size,
    compresslevel,
):
    with pytest.raises(ValueError):
        ApiConfig.model_validate(
            {
                'compression': {
                    'gzip': {
                        'minimum_size': minimum_size,
                        'compresslevel': compresslevel,
                    }
                }
            }
        )


def test_create_app_gzips_streaming_octet_responses(tmp_path, monkeypatch):
    config_path = tmp_path / 'restapi.json'
    config_path.write_text(json.dumps({}), encoding='utf8')
    monkeypatch.setenv(API_CONFIG_ENV_VAR, str(config_path))

    app = create_app()
    payload = b"<UPF version='2.0.1'>" + b'Si pseudo metadata ' * 200
    app.add_api_route(
        '/test-file',
        lambda: StreamingResponse(
            iter((payload[:1500], payload[1500:])),
            media_type='application/octet-stream',
        ),
    )

    with TestClient(app) as client:
        with client.stream(
            'GET',
            '/test-file',
            headers={'Accept-Encoding': 'gzip'},
        ) as response:
            assert response.status_code == 200
            assert response.headers['content-encoding'] == 'gzip'
            assert 'accept-encoding' in response.headers['vary'].lower()
            compressed = b''.join(response.iter_raw())
            assert len(compressed) < len(payload)
            assert gzip.decompress(compressed) == payload


def test_create_app_can_disable_gzip(tmp_path, monkeypatch):
    config_path = tmp_path / 'restapi.json'
    config_path.write_text(
        json.dumps({'compression': {'gzip': {'enabled': False}}}),
        encoding='utf8',
    )
    monkeypatch.setenv(API_CONFIG_ENV_VAR, str(config_path))

    app = create_app()
    payload = b'large uncompressed response ' * 100
    app.add_api_route(
        '/test-file',
        lambda: Response(content=payload, media_type='application/octet-stream'),
    )

    response = TestClient(app).get(
        '/test-file',
        headers={'Accept-Encoding': 'gzip'},
    )

    assert response.status_code == 200
    assert 'content-encoding' not in response.headers
    assert response.content == payload


def test_create_app_respects_gzip_minimum_size(tmp_path, monkeypatch):
    config_path = tmp_path / 'restapi.json'
    config_path.write_text(
        json.dumps({'compression': {'gzip': {'minimum_size': 1024}}}),
        encoding='utf8',
    )
    monkeypatch.setenv(API_CONFIG_ENV_VAR, str(config_path))

    app = create_app()
    payload = b'small response'
    app.add_api_route(
        '/small-file',
        lambda: Response(content=payload, media_type='application/octet-stream'),
    )

    response = TestClient(app).get(
        '/small-file',
        headers={'Accept-Encoding': 'gzip'},
    )

    assert response.status_code == 200
    assert 'content-encoding' not in response.headers
    assert response.content == payload


@pytest.mark.parametrize(
    ('allow_origin_regex', 'allowed_origins', 'denied_origins'),
    [
        (
            DEFAULT_CORS_ALLOW_ORIGIN_REGEX,
            ['http://localhost', 'https://localhost:8000', 'http://127.0.0.1:5173'],
            ['http://localhost.example.org', 'http://127.0.0.2:5173', 'https://localhost:not-a-port'],
        ),
        (
            r'https://.*\.example\.net(:\d+)?',
            ['https://ui.example.net', 'https://nested.ui.example.net:9443'],
            ['http://ui.example.net', 'https://example.net', 'https://ui.example.org'],
        ),
        (
            r'https?://localhost:(3000|5173)',
            ['http://localhost:3000', 'https://localhost:5173'],
            ['http://localhost', 'http://localhost:8000', 'https://localhost:3000.example.org'],
        ),
    ],
)
def test_create_app_applies_cors_origin_regex(
    tmp_path,
    monkeypatch,
    allow_origin_regex,
    allowed_origins,
    denied_origins,
):
    config_path = tmp_path / 'restapi.json'
    config_path.write_text(
        json.dumps(
            {
                'cors': {
                    'allow_origins': [],
                    'allow_origin_regex': allow_origin_regex,
                }
            }
        ),
        encoding='utf8',
    )
    monkeypatch.setenv(API_CONFIG_ENV_VAR, str(config_path))

    app = create_app()

    client = TestClient(app)
    for origin in allowed_origins:
        response = client.get('/v0/server/info', headers={'Origin': origin})
        assert response.status_code == 200
        assert response.headers['access-control-allow-origin'] == origin

    for origin in denied_origins:
        response = client.get('/v0/server/info', headers={'Origin': origin})
        assert response.status_code == 200
        assert 'access-control-allow-origin' not in response.headers
