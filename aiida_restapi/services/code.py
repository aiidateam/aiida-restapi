"""Operations for AiiDA Codes."""

import shlex
import shutil
from pathlib import Path, PurePosixPath
from uuid import UUID
from zipfile import ZIP_DEFLATED, ZipFile

import yaml
from aiida import orm
from aiida.manage import get_manager
from aiida.plugins.entry_point import get_entry_point_names

from aiida_restapi.common.exceptions import CodeConflict, InvalidRequestError
from aiida_restapi.common.types import EntityIdentifier
from aiida_restapi.models.code import DuplicateCodeFields
from aiida_restapi.services.computer import ComputerService
from aiida_restapi.services.node import NodeService
from aiida_restapi.services.user import UserService

_computer_service = ComputerService()
_node_service = NodeService()
_user_service = UserService()


def load_code(identifier: EntityIdentifier) -> orm.AbstractCode:
    """Load a Code by node UUID or PK.

    :param identifier: The node UUID or PK.
    :return: The loaded Code.
    :raises NotExistent: If the node does not exist.
    :raises InvalidRequestError: If the node is not a Code.
    """
    node = _node_service.load_one(identifier)
    if not isinstance(node, orm.AbstractCode):
        raise InvalidRequestError('The selected node is not a Code.')
    return node


def prepare_diagnostics(identifier: EntityIdentifier) -> str:
    """Validate an InstalledCode for diagnostics and return its UUID.

    :param identifier: Code UUID or PK.
    :return: UUID for the diagnostic worker.
    :raises InvalidRequestError: If the node or its Computer cannot be tested.
    :raises NotExistent: If the Code or its Computer configuration does not exist.
    """
    code = _node_service.load_one(identifier)
    if not isinstance(code, orm.InstalledCode):
        raise InvalidRequestError('Only InstalledCodes can be tested.')
    _computer_service.validate_computer_for_testing(code.computer)
    return code.uuid


def set_hidden(code: orm.AbstractCode, hidden: bool) -> None:
    """Set whether a Code is hidden from the default CLI listing.

    :param code: The stored Code to modify.
    :param hidden: Whether the Code should be hidden.
    """
    code.is_hidden = hidden


def duplicate_code(code: orm.AbstractCode, fields: DuplicateCodeFields) -> orm.AbstractCode:
    """Create a visible duplicate, preserving its subtype and repository.

    CLI-style label uniqueness is checked before storing. The check is not
    atomic with concurrent Code creation.

    :param code: The stored Code to duplicate.
    :param fields: The new label and optional subtype-compatible overrides.
    :return: The stored duplicate.
    :raises CodeConflict: If the requested label is already in use.
    :raises InvalidRequestError: If an override is invalid for this Code.
    """
    label = fields['label']
    if not label.strip() or '@' in label:
        raise InvalidRequestError('Code label must not be blank or contain @.')
    if 'computer' in fields and not isinstance(code, orm.InstalledCode):
        raise InvalidRequestError('Only installed and containerized Codes have a Computer.')
    if ('engine_command' in fields or 'image_name' in fields) and not isinstance(code, orm.ContainerizedCode):
        raise InvalidRequestError('Only containerized Codes have an engine command or image name.')
    if 'filepath_executable' in fields and not isinstance(code, (orm.InstalledCode, orm.PortableCode)):
        raise InvalidRequestError('This Code type does not support executable path overrides.')
    plugin = fields.get('default_calc_job_plugin')
    if plugin is not None and plugin not in get_entry_point_names('aiida.calculations'):
        raise InvalidRequestError('The requested calculation plugin is not registered.')

    computer = None
    if isinstance(code, orm.InstalledCode):
        computer = code.computer
        if 'computer' in fields:
            identifier = fields['computer']
            try:
                computer_id: EntityIdentifier = UUID(identifier) if isinstance(identifier, str) else identifier
            except ValueError as exception:
                raise InvalidRequestError('Computer must be identified by UUID or PK.') from exception
            computer = _computer_service.load_one(computer_id)
    matching = orm.QueryBuilder().append(orm.AbstractCode, filters={'label': label}, project='id', tag='code')
    if computer is not None:
        matching.append(orm.Computer, with_node='code', filters={'id': computer.pk})
    if matching.first():
        raise CodeConflict('A Code with the requested label already exists.')

    user = _user_service.load_default_user()
    duplicate = code.clone()
    duplicate.base.extras.clear()
    try:
        duplicate.user = user
        duplicate.label = label
        for key in (
            'description',
            'default_calc_job_plugin',
            'prepend_text',
            'append_text',
            'use_double_quotes',
            'with_mpi',
            'wrap_cmdline_params',
            'filepath_executable',
            'engine_command',
            'image_name',
        ):
            if key in fields:
                setattr(duplicate, key, fields[key])
        if computer is not None:
            duplicate.computer = computer
        duplicate.is_hidden = False
    except (TypeError, ValueError) as exception:
        raise InvalidRequestError(str(exception)) from exception

    with get_manager().get_profile_storage().transaction():
        duplicate.store()
        if fields.get('hide_original', False):
            code.is_hidden = True
    return duplicate


def export_code(code: orm.AbstractCode, directory: Path) -> Path:
    """Export CLI setup YAML, including portable repository files in a ZIP.

    :param code: The Code to export.
    :param directory: Caller-owned temporary download directory.
    :return: Path of the generated YAML or ZIP file.
    """
    portable = isinstance(code, orm.PortableCode)
    context = {'repository_dump_path': Path('files'), 'written': True} if portable else None
    setup = code.serialize(schema='cli', context=context, exclude_none=True)
    plugin = setup.pop('input_plugin', None)
    if plugin is not None:
        setup['default_calc_job_plugin'] = plugin
    content = yaml.safe_dump(setup, sort_keys=False, allow_unicode=True).encode('utf-8')
    if not portable:
        path = directory / f'{code.uuid}.yaml'
        path.write_bytes(content)
        return path

    path = directory / f'{code.uuid}.zip'
    with ZipFile(path, 'w', compression=ZIP_DEFLATED) as archive:
        archive.writestr('code.yaml', content)
        for root, _, filenames in code.base.repository.walk():
            for filename in filenames:
                relative_path = PurePosixPath(str(root)) / filename
                with code.base.repository.open(str(relative_path), 'rb') as source:
                    with archive.open(str(PurePosixPath('files') / relative_path), 'w') as destination:
                        shutil.copyfileobj(source, destination)
    return path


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
