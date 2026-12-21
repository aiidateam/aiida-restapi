"""Operations for Computer transport configuration."""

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

