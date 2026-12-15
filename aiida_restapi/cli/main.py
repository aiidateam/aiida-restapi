import os

import click
import uvicorn

from aiida_restapi.config import (
    PROFILE_ENV_VAR,
    READ_ONLY_ENV_VAR,
    ROOT_PATH_ENV_VAR,
    load_config,
)


@click.group()
def cli() -> None:
    """AiiDA REST API management CLI."""


@cli.command()
@click.option('--root-path', default=None, help='External URL path prefix behind a proxy.')
@click.option('--host', default='127.0.0.1', show_default=True)
@click.option('--port', default=8000, show_default=True, type=int)
@click.option('--read-only/--read-write', default=None, help='Enable or disable state-changing routes.')
@click.option('--watch', is_flag=True)
@click.option('-p', '--profile', default=None, help='AiiDA profile to load for this REST API instance.')
def start(
    *,
    root_path: str | None,
    read_only: bool | None,
    watch: bool,
    host: str,
    port: int,
    profile: str | None,
) -> None:
    """Start the AiiDA REST API service.

    :param root_path: The root path to mount the API under.
    :param read_only: If set, the API will be started in read-only mode.
    :param watch: If set, the API will watch for code changes and reload automatically.
    :type watch: bool
    :param host: The host address to bind the API service to.
    :type host: str
    :param port: The port number to bind the API service to.
    :type port: int
    :param profile: The name of the AiiDA profile to load.
    :type profile: str | None
    """

    try:
        config = load_config(root_path=root_path, read_only=read_only, profile=profile)
    except (OSError, ValueError) as exception:
        raise click.ClickException(f'Invalid REST API configuration: {exception}') from exception

    if config.profile is not None:
        from aiida import load_profile
        from aiida.common.exceptions import ConfigurationError, InvalidOperation, ProfileConfigurationError

        try:
            load_profile(config.profile)
        except (ConfigurationError, InvalidOperation, ProfileConfigurationError) as exception:
            raise click.ClickException(f"Unable to load AiiDA profile '{config.profile}': {exception}") from exception

        os.environ[PROFILE_ENV_VAR] = config.profile

    os.environ[ROOT_PATH_ENV_VAR] = config.root_path
    os.environ[READ_ONLY_ENV_VAR] = '1' if config.read_only else '0'

    click.echo(f'Starting REST API (read_only={config.read_only}, watch={watch}) on {host}:{port}')

    uvicorn.run(
        'aiida_restapi.main:create_app',
        root_path=config.root_path,
        host=host,
        port=port,
        reload=watch,
        reload_dirs=['aiida_restapi'],
        factory=True,
    )
