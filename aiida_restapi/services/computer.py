"""Computer configuration, validation, and diagnostics."""

import re
import shlex
import typing as t
from collections.abc import Mapping
from pathlib import Path, PurePosixPath
from uuid import uuid4

from aiida import orm
from aiida.common.exceptions import NotExistent
from aiida.transports import Transport

from aiida_restapi.common.exceptions import ConfigurationConflict, InvalidRequestError
from aiida_restapi.services.user import UserService

Check = dict[str, str]

_user_service = UserService()


def configuration_status(computer: orm.Computer) -> dict[str, bool]:
    """Return the default user's non-sensitive configuration status.

    :param computer: The stored Computer to inspect.
    :return: Configuration presence and, if configured, its enabled status.
    :raises NotExistent: If there is no default user.
    """
    user = _user_service.load_default_user()
    try:
        authinfo = computer.get_authinfo(user)
    except NotExistent:
        return {'configured': False}
    return {'configured': True, 'enabled': authinfo.enabled}


def configure(
    computer: orm.Computer,
    params: Mapping[str, object],
    expected_configured: bool | None = None,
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

    user = _user_service.load_default_user()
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


def validate_computer_for_testing(computer: orm.Computer) -> tuple[orm.AuthInfo, dict[str, t.Any]]:
    """Validate a snapshot of the authentication options before opening a transport.

    :param computer: The Computer whose default-user configuration will be tested.
    :return: AuthInfo and the validated authentication-option snapshot.
    :raises InvalidRequestError: If the transport, configuration, or SSH policy is unsupported.
    :raises NotExistent: If the default user or Computer configuration is missing.
    """
    if computer.transport_type not in {'core.local', 'core.ssh'}:
        raise InvalidRequestError('Only core.local and core.ssh Computers can be tested.')
    authinfo = computer.get_authinfo(_user_service.load_default_user())
    if not authinfo.enabled:
        raise InvalidRequestError('The Computer is disabled for the default user.')
    options = authinfo.get_auth_params()
    if computer.transport_type == 'core.ssh' and not has_strict_ssh_host_key_policy(options):
        raise InvalidRequestError('The Computer has unsafe SSH authentication settings.')
    return authinfo, options


def _check(name: str, action: t.Callable[[], None]) -> Check:
    """Run one external check without exposing remote output or credentials."""
    try:
        action()
    except Exception as exception:
        return {'name': name, 'status': 'failed', 'detail': f'{type(exception).__name__} during check'}
    return {'name': name, 'status': 'passed'}


def _check_workdir(
    transport: Transport, authinfo: orm.AuthInfo, username: str, local_dir: Path
) -> tuple[list[Check], str]:
    """Test a file round trip and report whether its remote directory was cleaned up."""
    directory = ''
    remote_file = ''
    attempted = False
    created = False

    def transfer() -> None:
        nonlocal directory, remote_file, attempted, created
        workdir = authinfo.get_workdir().format(username=username)
        directory = str(PurePosixPath(workdir) / f'.aiida-restapi-test-{uuid4()}')
        remote_file = str(PurePosixPath(directory) / 'probe')
        transport.makedirs(workdir, ignore_existing=True)
        attempted = True
        transport.mkdir(directory)
        created = True
        source = local_dir / 'source'
        destination = local_dir / 'destination'
        content = 'AiiDA Computer transport test\n'
        source.write_text(content, encoding='utf-8')
        transport.putfile(str(source), remote_file, overwrite=False)
        transport.getfile(remote_file, str(destination))
        if destination.read_text(encoding='utf-8') != content:
            raise RuntimeError('Retrieved contents differ.')

    checks = [_check('workdir', transfer)]
    if created:

        def remove_probe() -> None:
            if transport.path_exists(remote_file):
                transport.remove(remote_file)
            transport.rmdir(directory)

        cleanup_check = _check('cleanup', remove_probe)
        checks.append(cleanup_check)
        return checks, 'complete' if cleanup_check['status'] == 'passed' else 'failed'
    return checks, 'unknown' if attempted else 'not_needed'


def check_computer(computer: orm.Computer, local_dir: Path) -> dict[str, t.Any]:
    """Run Computer checks; remote work-directory and transfer operations have side effects.

    :param computer: The stored Computer to test.
    :param local_dir: Caller-owned directory for temporary transfer files.
    :return: Per-check outcomes and the remote cleanup state.
    :raises InvalidRequestError: If the Computer cannot be tested.
    :raises NotExistent: If the default user or Computer configuration is missing.
    """
    authinfo, options = validate_computer_for_testing(computer)
    checks: list[Check] = []
    cleanup = 'not_needed'
    username: str | None = None

    try:
        transport = computer.get_transport_class()(machine=computer.hostname, **options)
        with transport:
            checks.append({'name': 'connection', 'status': 'passed'})

            def shell() -> None:
                status, stdout, stderr = transport.exec_command_wait('echo -n')
                if status or stdout or stderr:
                    raise RuntimeError('Unexpected command output or exit status.')

            checks.append(_check('shell', shell))

            def scheduler() -> None:
                instance = computer.get_scheduler()
                instance.set_transport(transport)
                instance.get_jobs(as_dict=True)

            checks.append(_check('scheduler', scheduler))

            def remote_username() -> None:
                nonlocal username
                result = transport.whoami()
                if not result:
                    raise RuntimeError('Remote username is empty.')
                username = result

            checks.append(_check('username', remote_username))
            if username is None:
                checks.append({'name': 'workdir', 'status': 'skipped', 'detail': 'Remote username unavailable.'})
            else:
                workdir_checks, cleanup = _check_workdir(transport, authinfo, username, local_dir)
                checks.extend(workdir_checks)
    except Exception as exception:
        failure = {'name': 'connection', 'status': 'failed', 'detail': f'{type(exception).__name__} during connection'}
        if checks:
            checks[0] = failure
            cleanup = 'unknown'
        else:
            checks.append(failure)

    return {'status': 'completed', 'checks': checks, 'cleanup': cleanup}
