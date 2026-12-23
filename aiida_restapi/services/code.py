"""Operations for AiiDA Codes."""

import shlex

from aiida import orm

from aiida_restapi.services.computer import ComputerService

_computer_service = ComputerService()


def check_installed_code(code: orm.InstalledCode) -> dict[str, str]:
    """Check a regular executable file without invoking it.

    :param code: The InstalledCode to inspect.
    :return: The check status and, when applicable, a machine-readable reason.
    :raises InvalidRequestError: If the Code's Computer cannot be tested.
    :raises NotExistent: If the default user or Computer configuration is missing.
    """
    executable = code.filepath_executable
    if not executable.is_absolute():
        return {'status': 'skipped', 'reason': 'relative_path'}
    _, options = _computer_service.validate_computer_for_testing(code.computer)
    try:
        transport = code.computer.get_transport_class()(machine=code.computer.hostname, **options)
        with transport:
            if not transport.isfile(str(executable)):
                return {'status': 'failed', 'reason': 'not_file'}
            status, _, _ = transport.exec_command_wait(f'test -x {shlex.quote(str(executable))}')
            if status == 0:
                return {'status': 'passed'}
            if status == 1:
                return {'status': 'failed', 'reason': 'not_executable'}
            return {'status': 'failed', 'reason': 'check_failed'}
    except Exception:
        return {'status': 'failed', 'reason': 'connection_or_check_failed'}
