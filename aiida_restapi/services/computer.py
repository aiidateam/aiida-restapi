"""Operations for Computer transport configuration."""

from collections.abc import Mapping

from aiida import orm
from aiida.common.exceptions import NotExistent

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


def has_strict_ssh_host_key_policy(options: Mapping[str, object]) -> bool:
    """Return whether SSH options require verification against trusted host keys.

    :param options: A snapshot of SSH transport options.
    :return: Whether the effective policy is RejectPolicy.
    """
    return options.get('key_policy', 'RejectPolicy') == 'RejectPolicy'

