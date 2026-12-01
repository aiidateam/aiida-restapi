"""Configuration of API"""

import os
from pathlib import Path

import pydantic as pdt

from aiida_restapi import __version__

API_CONFIG = {
    'PREFIX': '/v0',
    'VERSION': __version__,
}

DEFAULT_CORS_ALLOW_ORIGIN_REGEX = r'https?://(localhost|127\.0\.0\.1)(:\d+)?'
API_CONFIG_ENV_VAR = 'AIIDA_RESTAPI_CONFIG'


class StrictConfigModel(pdt.BaseModel):
    """Base model for configuration that rejects unknown fields."""

    model_config = pdt.ConfigDict(extra='forbid')


class CorsConfig(StrictConfigModel):
    """API CORS configuration."""

    allow_origins: list[str] = pdt.Field(
        default_factory=list,
        description='List of allowed CORS origins',
    )
    allow_origin_regex: str = pdt.Field(
        DEFAULT_CORS_ALLOW_ORIGIN_REGEX,
        description='Regex for allowed CORS origins',
    )


class GzipConfig(StrictConfigModel):
    """Gzip compression settings for HTTP responses."""

    enabled: bool = pdt.Field(
        True,
        description='Whether to gzip responses when accepted by the client',
    )
    minimum_size: int = pdt.Field(
        500,
        ge=0,
        description='Minimum response size in bytes before gzip compression',
    )
    compresslevel: int = pdt.Field(
        6,
        ge=0,
        le=9,
        description='Gzip compression level from 0 (none) to 9 (maximum)',
    )


class CompressionConfig(StrictConfigModel):
    """HTTP response compression settings."""

    gzip: GzipConfig = pdt.Field(
        default_factory=GzipConfig,
        description='Gzip response compression settings',
    )


class ApiConfig(StrictConfigModel):
    """REST API configuration instance."""

    cors: CorsConfig = pdt.Field(
        default_factory=CorsConfig,
        description='CORS configuration for the API',
    )
    compression: CompressionConfig = pdt.Field(
        default_factory=CompressionConfig,
        description='HTTP response compression configuration',
    )


def load_config(path: str | Path | None = None) -> ApiConfig:
    """Load API configuration from JSON, if configured."""
    config_path = path or os.getenv(API_CONFIG_ENV_VAR)
    if config_path is None:
        return ApiConfig()

    path = Path(config_path).expanduser()
    return ApiConfig.model_validate_json(path.read_text(encoding='utf8'))
