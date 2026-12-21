"""Operations and validation for Computer transport configuration."""

import re
import shlex
import typing as t
from collections.abc import Mapping

from aiida import orm
from aiida.common.exceptions import NotExistent

from aiida_restapi.common.exceptions import ConfigurationConflict, InvalidRequestError
from aiida_restapi.services.user import load_default_user


def configuration_status(computer: orm.Computer) -> dict[str, bool]:
    """Return the default user's non-sensitive configuration status.

    :param computer: The stored Computer to inspect.
    :return: Configuration presence and, if configured, its enabled status.
    :raises NotExistent: If there is no default user.
    """
    user = load_default_user()
    try:
        authinfo = computer.get_authinfo(user)
    except NotExistent:
        return {'configured': False}
    return {'configured': True, 'enabled': authinfo.enabled}


def configure(
    computer: orm.Computer, params: dict[str, t.Any], expected_configured: bool | None = None
) -> dict[str, bool]:
    """Update transport options for the default user without exposing them.

    The optional presence precondition is best-effort, not an atomic concurrency check.

    :param computer: The stored Computer to configure.
    :param params: Transport options to update; omitted options are retained.
    :param expected_configured: Expected prior configuration presence, if provided.
    :return: Configuration presence and enabled status.
    :raises ConfigurationConflict: If the presence precondition does not match.
    :raises InvalidRequestError: If the transport or options are unsupported or unsafe.
    :raises NotExistent: If the profile has no default user.
    :raises ValidationError: If AiiDA rejects the transport configuration.
    """
    if computer.transport_type not in {'core.local', 'core.ssh'}:
        raise InvalidRequestError('Only core.local and core.ssh transports can currently be configured.')
    if not params.keys() <= set(computer.get_transport_class().get_valid_auth_params()):
        raise InvalidRequestError('Configuration includes options unsupported by this transport.')

    user = load_default_user()
    try:
        existing = computer.get_authinfo(user).get_auth_params()
        configured = True
    except NotExistent:
        existing = {}
        configured = False
    if expected_configured is not None and expected_configured != configured:
        raise ConfigurationConflict('Computer configuration changed. Refresh before retrying.')
    if computer.transport_type == 'core.ssh':
        combined = {**existing, **params}
        if not has_strict_ssh_host_key_policy(combined):
            raise InvalidRequestError('Set key_policy to RejectPolicy before configuring this Computer.')
        try:
            validate_ssh_proxies(combined.get('proxy_jump'), combined.get('proxy_command'))
        except ValueError as error:
            raise InvalidRequestError(str(error)) from error

    authinfo = computer.configure(user=user, **params)
    return {'configured': True, 'enabled': authinfo.enabled}


def has_strict_ssh_host_key_policy(options: Mapping[str, object]) -> bool:
    """Return whether SSH options require verification against trusted host keys.

    :param options: A snapshot of SSH transport options.
    :return: Whether the effective policy is RejectPolicy.
    """
    return options.get('key_policy', 'RejectPolicy') == 'RejectPolicy'


def validate_ssh_proxies(proxy_jump: str | None, proxy_command: str | None) -> None:
    """Validate mutually exclusive proxy settings supported by AiiDA's SSH transport.

    :param proxy_jump: Comma-separated SSH jump hosts, if supplied.
    :param proxy_command: Command used as the SSH proxy, if supplied.
    :raises ValueError: If the settings are mutually exclusive or malformed.
    """
    if proxy_jump and proxy_command:
        raise ValueError('Choose either ProxyJump or ProxyCommand, not both.')
    if proxy_jump:
        if len(proxy_jump) > 1024:
            raise ValueError('ProxyJump is too long.')
        for hop in proxy_jump.split(','):
            match = re.fullmatch(
                r'(?:(?P<user>[A-Za-z0-9_][A-Za-z0-9_.-]{0,63})@)?'
                r'(?P<host>[A-Za-z0-9][A-Za-z0-9.-]{0,252})'
                r'(?::(?P<port>[0-9]{1,5}))?',
                hop,
            )
            if not match or int(match.group('port') or '22') not in range(1, 65536):
                raise ValueError('Invalid ProxyJump host, username, or port.')
    if proxy_command:
        if len(proxy_command) > 2048 or any(char in proxy_command for char in '\r\n\0'):
            raise ValueError('Invalid ProxyCommand.')
        try:
            parts = shlex.split(proxy_command)
        except ValueError as error:
            raise ValueError('Invalid ProxyCommand.') from error
        if not parts or not parts[0]:
            raise ValueError('Invalid ProxyCommand.')
