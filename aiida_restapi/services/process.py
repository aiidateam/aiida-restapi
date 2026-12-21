"""REST API process service."""

from __future__ import annotations

import os
import shutil
import tempfile
import typing as t
from pathlib import Path, PurePosixPath

from aiida import engine, orm
from aiida.common import exceptions
from aiida.common.links import LinkType
from aiida.engine.daemon.client import get_daemon_client
from aiida.engine.processes import control
from aiida.plugins.entry_point import load_entry_point_from_string

from aiida_restapi.common.results import PaginatedResults
from aiida_restapi.common.types import EntityIdentifier
from aiida_restapi.jsonapi.models.aiida import (
    CalcJobOutputAttributes,
    ProcessActionAttributes,
    ProcessReportAttributes,
    ProcessReportResource,
    ProcessStatusAttributes,
)
from aiida_restapi.models.process import ProcessSubmission
from aiida_restapi.query import CollectionQueryParams

from .entity import EntityService

INPUT_LINK_TYPES = (LinkType.INPUT_CALC, LinkType.INPUT_WORK)
OUTPUT_LINK_TYPES = (LinkType.CREATE, LinkType.RETURN)
CALL_LINK_TYPES = (LinkType.CALL_CALC, LinkType.CALL_WORK)
MAX_OUTPUT_CHUNK_SIZE = 1024 * 1024


class ProcessService(EntityService[orm.Node, orm.Node.ReadModel]):
    """Service for AiiDA process operations."""

    def __init__(self) -> None:
        super().__init__(orm.Node)

    def submit(self, submission: ProcessSubmission) -> orm.ProcessNode:
        """Resolve node references and submit the requested process."""
        try:
            entry_point_process = load_entry_point_from_string(
                submission.entry_point,
            )
        except ValueError as exception:
            raise exceptions.EntryPointError(str(exception)) from exception
        inputs = self._resolve_inputs(submission.inputs)
        return engine.submit(entry_point_process, **inputs)

    def load_process(self, identifier: EntityIdentifier) -> orm.ProcessNode:
        """Load and validate a process identifier."""
        node = self.load_one(identifier)
        if not isinstance(node, orm.ProcessNode):
            raise exceptions.InvalidOperation(f'Node<{identifier}> is not a process.')
        return node

    def dump(self, identifier: EntityIdentifier, directory: Path) -> Path:
        """ZIP an AiiDA process dump in a caller-owned temporary directory.

        :param identifier: UUID or PK of a terminated, sealed process.
        :param directory: Existing directory whose lifetime the caller manages.
        :return: Path to the generated ZIP, including called subprocesses' stored files.
        :raises exceptions.InvalidOperation: If the node is not a terminated, sealed process.
        """
        process = self.load_process(identifier)
        if not process.is_terminated or not process.is_sealed:
            raise exceptions.InvalidOperation('Raw downloads require a terminated, sealed process.')
        dump_path = directory / 'raw_data'
        process.dump(output_path=dump_path)
        return Path(shutil.make_archive(str(directory / f'{process.uuid}_raw'), 'zip', dump_path))

    def status(self, process: orm.ProcessNode) -> ProcessStatusAttributes:
        """Return the process status fields exposed by the REST API."""
        attributes = process.base.attributes.all
        if process.pk is None:
            raise exceptions.NotExistent(f'Process<{process.uuid}> does not exist.')
        return ProcessStatusAttributes(
            pk=process.pk,
            process_label=process.process_label,
            node_type=process.node_type,
            process_type=process.process_type,
            process_state=attributes.get('process_state'),
            process_status=attributes.get('process_status'),
            paused=process.paused,
            exit_status=attributes.get('exit_status'),
            exit_message=attributes.get('exit_message'),
            ctime=process.ctime,
            mtime=process.mtime,
        )

    def links(
        self,
        process: orm.ProcessNode,
        direction: t.Literal['incoming', 'outgoing'],
        link_types: tuple[LinkType, ...],
        query_params: CollectionQueryParams,
    ) -> PaginatedResults[dict[str, t.Any]]:
        """Return a paginated subset of the process's provenance links."""
        link_manager = getattr(process.base.links, f'get_{direction}')(
            link_type=link_types,
        )
        link_triples = link_manager.all()
        total = len(link_triples)
        page = link_triples[query_params.offset : query_params.offset + query_params.limit]
        data = []

        for triple in page:
            source_uuid, target_uuid = (
                (triple.node.uuid, process.uuid) if direction == 'incoming' else (process.uuid, triple.node.uuid)
            )
            data.append(
                {
                    'link_id': f'{source_uuid}:{target_uuid}',
                    'source': str(source_uuid),
                    'target': str(target_uuid),
                    'link_label': triple.link_label,
                    'link_type': triple.link_type.value,
                }
            )

        return PaginatedResults(
            total=total,
            offset=query_params.offset,
            limit=query_params.limit,
            data=data,
        )

    def children(
        self,
        process: orm.ProcessNode,
        query_params: CollectionQueryParams,
    ) -> PaginatedResults[dict[str, t.Any]]:
        """Return direct child-process links."""
        if not isinstance(process, orm.WorkflowNode):
            return PaginatedResults(
                total=0,
                offset=query_params.offset,
                limit=query_params.limit,
                data=[],
            )
        return self.links(process, 'outgoing', CALL_LINK_TYPES, query_params)

    def inputs(
        self,
        process: orm.ProcessNode,
        query_params: CollectionQueryParams,
    ) -> PaginatedResults[dict[str, t.Any]]:
        """Return links for process inputs."""
        return self.links(process, 'incoming', INPUT_LINK_TYPES, query_params)

    def outputs(
        self,
        process: orm.ProcessNode,
        query_params: CollectionQueryParams,
    ) -> PaginatedResults[dict[str, t.Any]]:
        """Return links for process outputs."""
        return self.links(process, 'outgoing', OUTPUT_LINK_TYPES, query_params)

    def paused_descendants(self, process: orm.ProcessNode) -> list[orm.ProcessNode]:
        """Return paused, non-terminated processes in the called process tree."""
        return [
            descendant
            for descendant in (process, *process.called_descendants)
            if (isinstance(descendant, orm.ProcessNode) and descendant.paused and not descendant.is_terminated)
        ]

    def report(self, process: orm.ProcessNode) -> list[ProcessReportResource]:
        """Return report logs for a WorkChain subtree or a single process."""
        logs = orm.Log.collection.get_logs_for(process)
        if isinstance(process, orm.WorkChainNode):
            from aiida.common.log import LOG_LEVELS

            workchains = (
                descendant for descendant in process.called_descendants if isinstance(descendant, orm.WorkChainNode)
            )
            logs.extend(entry for workchain in workchains for entry in orm.Log.collection.get_logs_for(workchain))
            minimum_level = LOG_LEVELS['REPORT']
            logs = [entry for entry in logs if LOG_LEVELS[entry.levelname] >= minimum_level]

        return [
            ProcessReportResource(
                id=str(entry.pk),
                type='process-report',
                attributes=ProcessReportAttributes(
                    time=entry.time,
                    loggername=entry.loggername,
                    levelname=entry.levelname,
                    message=entry.message,
                    metadata=entry.metadata,
                ),
            )
            for entry in sorted(logs, key=lambda item: (item.time, item.pk))
        ]

    def calculation_output(
        self,
        identifier: EntityIdentifier,
        *,
        path: str | None,
        offset: int,
        limit: int | None,
    ) -> CalcJobOutputAttributes:
        """Read a snapshot or requested chunk from a CalcJob's output file."""
        node = orm.load_node(identifier)
        if not isinstance(node, orm.CalcJobNode):
            raise exceptions.InvalidOperation(f'Node<{identifier}> is not a CalcJob.')

        filename = self._output_filename(node, path)
        content, start, total_size, complete, reset, available = self._read_output_file(node, filename, offset, limit)
        return CalcJobOutputAttributes(
            filename=filename,
            content=content.decode('utf-8', errors='replace'),
            offset=start,
            next_offset=start + len(content),
            total_size=total_size,
            available=available,
            complete=complete,
            reset=reset,
        )

    def control(
        self,
        identifier: EntityIdentifier,
        action: t.Literal['play', 'pause', 'kill'],
        *,
        force: bool = False,
    ) -> ProcessActionAttributes:
        """Apply an AiiDA process control operation."""
        process = self.load_process(identifier)
        if process.is_terminated:
            raise exceptions.InvalidOperation(f'Process<{process.pk}> has already terminated.')
        if not get_daemon_client().is_daemon_running:
            raise exceptions.InvalidOperation('The AiiDA daemon must be running to control a process.')

        try:
            if action == 'play':
                if not process.paused:
                    raise exceptions.InvalidOperation(f'Process<{process.pk}> is not paused.')
                control.play_processes([process])
            elif action == 'pause':
                if process.paused:
                    raise exceptions.InvalidOperation(f'Process<{process.pk}> is already paused.')
                control.pause_processes(
                    [process],
                    msg_text='Paused through the AiiDA REST API',
                )
            else:
                control.kill_processes(
                    [process],
                    msg_text='Killed through the AiiDA REST API',
                    force=force,
                )
        except control.ProcessTimeoutException as exception:
            raise exceptions.InvalidOperation(str(exception)) from exception

        status = self.status(process)
        return ProcessActionAttributes(
            action=action,
            process_uuid=str(process.uuid),
            process_state=status.process_state,
            paused=status.paused,
        )

    @staticmethod
    def _resolve_inputs(inputs: dict[str, t.Any]) -> dict[str, t.Any]:
        """Resolve nested ``*.uuid`` input references to stored AiiDA nodes."""
        uuid_suffix = '.uuid'
        resolved = {}

        for key, value in inputs.items():
            if isinstance(value, dict):
                resolved[key] = ProcessService._resolve_inputs(value)
            elif key.endswith(uuid_suffix):
                resolved[key[: -len(uuid_suffix)]] = orm.load_node(uuid=value)
            else:
                resolved[key] = value

        return resolved

    @staticmethod
    def _output_filename(calcjob: orm.CalcJobNode, path: str | None) -> str:
        filename = path or calcjob.get_option('output_filename')
        if filename is None:
            try:
                process_class = t.cast(type[engine.CalcJob], calcjob.process_class)
                option = process_class.spec_options.get('output_filename')
            except ValueError as exception:
                raise exceptions.InvalidOperation(
                    f'Could not load the process class for CalcJob<{calcjob.pk}>.'
                ) from exception
            if option is not None and option.has_default():
                filename = option.default
        if not filename:
            raise exceptions.InvalidOperation(
                'No output filename is defined for this CalcJob; provide a relative path.'
            )
        relative_path = PurePosixPath(filename)
        if relative_path.is_absolute() or '..' in relative_path.parts or relative_path == PurePosixPath('.'):
            raise exceptions.InvalidOperation('The CalcJob output path must be a non-empty relative path.')
        return str(relative_path)

    @staticmethod
    def _read_output_file(
        calcjob: orm.CalcJobNode,
        filename: str,
        offset: int,
        limit: int | None,
    ) -> tuple[bytes, int, int, bool, bool, bool]:
        try:
            retrieved = calcjob.outputs.retrieved
        except AttributeError:
            retrieved = None

        if retrieved is not None:
            with retrieved.base.repository.open(filename, mode='rb') as handle:
                handle.seek(0, os.SEEK_END)
                total_size = handle.tell()
                reset = offset > total_size
                start = 0 if reset else offset
                handle.seek(start)
                content = handle.read(limit)
            return content, start, total_size, calcjob.is_sealed, reset, True

        try:
            remote_folder = calcjob.outputs.remote_folder
        except AttributeError:
            return b'', offset, 0, calcjob.is_sealed, False, False

        with tempfile.TemporaryDirectory() as temporary_directory:
            local_path = os.path.join(temporary_directory, 'calcjob-output')
            try:
                remote_folder.getfile(filename, local_path)
            except FileNotFoundError:
                if not calcjob.is_sealed:
                    return b'', offset, 0, False, False, False
                raise

            with open(local_path, 'rb') as handle:
                handle.seek(0, os.SEEK_END)
                total_size = handle.tell()
                reset = offset > total_size
                start = 0 if reset else offset
                handle.seek(start)
                content = handle.read(limit)
        return content, start, total_size, calcjob.is_sealed, reset, True
