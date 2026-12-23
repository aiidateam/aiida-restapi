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
ROOT_PATH_ENV_VAR = 'AIIDA_RESTAPI_ROOT_PATH'
READ_ONLY_ENV_VAR = 'AIIDA_RESTAPI_READ_ONLY'
PROFILE_ENV_VAR = 'AIIDA_RESTAPI_PROFILE'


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

    root_path: str = pdt.Field(
        '',
        description='External URL path prefix when served behind a proxy',
    )
    read_only: pdt.StrictBool = pdt.Field(
        False,
        description='Disable state-changing routes',
    )
    profile: str | None = pdt.Field(
        None,
        min_length=1,
        description='AiiDA profile to load',
    )
    cors: CorsConfig = pdt.Field(
        default_factory=CorsConfig,
        description='CORS configuration for the API',
    )
    compression: CompressionConfig = pdt.Field(
        default_factory=CompressionConfig,
        description='HTTP response compression configuration',
    )

    @pdt.field_validator('root_path')
    @classmethod
    def validate_root_path(cls, value: str) -> str:
        """Validate a path prefix and normalize the root to an empty prefix."""
        if value == '/':
            return ''
        if value and (not value.startswith('/') or value.endswith('/') or '?' in value or '#' in value):
            raise ValueError('root_path must be empty or start with / and have no trailing slash, query, or fragment')
        return value


def load_config(
    path: str | Path | None = None,
    *,
    root_path: str | None = None,
    read_only: bool | None = None,
    profile: str | None = None,
) -> ApiConfig:
    """Resolve configuration in order: defaults, JSON, environment, explicit overrides.

    :param path: JSON configuration file, overriding the configured file path.
    :param root_path: Explicit URL prefix override.
    :param read_only: Explicit read-only mode override.
    :param profile: Explicit AiiDA profile override.
    :return: Validated effective configuration.
    :raises ValueError: If a setting is invalid.
    :raises OSError: If the configuration file cannot be read.
    """
    config_path = path or os.getenv(API_CONFIG_ENV_VAR)
    if config_path is not None:
        config = ApiConfig.model_validate_json(Path(config_path).expanduser().read_text(encoding='utf8'))
    else:
        config = ApiConfig()

    values = config.model_dump()
    for field, env_var in (('root_path', ROOT_PATH_ENV_VAR), ('profile', PROFILE_ENV_VAR)):
        if env_var in os.environ:
            values[field] = os.environ[env_var]
    if read_only is None and READ_ONLY_ENV_VAR in os.environ:
        read_only_env = os.environ[READ_ONLY_ENV_VAR]
        if read_only_env not in ('0', '1'):
            raise ValueError(f'{READ_ONLY_ENV_VAR} must be 0 or 1')
        values['read_only'] = read_only_env == '1'
    for field, value in (('root_path', root_path), ('read_only', read_only), ('profile', profile)):
        if value is not None:
            values[field] = value
    return ApiConfig.model_validate(values)
