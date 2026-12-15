import os

import click
import uvicorn


@click.group()
def cli() -> None:
    """AiiDA REST API management CLI."""


@cli.command()
@click.option('--root-path', default='', show_default=True, help='The root path to mount the API under.')
@click.option('--host', default='127.0.0.1', show_default=True)
@click.option('--port', default=8000, show_default=True, type=int)
@click.option('--read-only', is_flag=True)
@click.option('--watch', is_flag=True)
@click.option('-p', '--profile', default=None, help='AiiDA profile to load for this REST API instance.')
def start(  # noqa: PLR0917
    root_path: str,
    read_only: bool,
    watch: bool,
    host: str,
    port: int,
    profile: str | None,
) -> None:
    """Start the AiiDA REST API service.

    :param root_path: The root path to mount the API under.
    :type root_path: str
    :param read_only: If set, the API will be started in read-only mode.
    :type read_only: bool
    :param watch: If set, the API will watch for code changes and reload automatically.
    :type watch: bool
    :param host: The host address to bind the API service to.
    :type host: str
    :param port: The port number to bind the API service to.
    :type port: int
    :param profile: The name of the AiiDA profile to load.
    :type profile: str | None
    """

    if profile is not None:
        from aiida import load_profile
        from aiida.common.exceptions import ConfigurationError, InvalidOperation, ProfileConfigurationError

        try:
            load_profile(profile)
        except (ConfigurationError, InvalidOperation, ProfileConfigurationError) as exception:
            raise click.ClickException(f"Unable to load AiiDA profile '{profile}': {exception}") from exception
        os.environ['AIIDA_RESTAPI_PROFILE'] = profile

    os.environ['AIIDA_RESTAPI_ROOT_PATH'] = root_path
    os.environ['AIIDA_RESTAPI_READ_ONLY'] = '1' if read_only else '0'

    click.echo(f'Starting REST API (read_only={read_only}, watch={watch}) on {host}:{port}')

    uvicorn.run(
        'aiida_restapi.main:create_app',
        root_path=root_path,
        host=host,
        port=port,
        reload=watch,
        reload_dirs=['aiida_restapi'],
        factory=True,
    )
