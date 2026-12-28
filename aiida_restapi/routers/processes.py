"""Declaration of FastAPI routers for AiiDA process operations."""

from __future__ import annotations

import typing as t
from pathlib import Path

from aiida import orm
from aiida.cmdline.utils.decorators import with_dbenv
from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import FileResponse

from aiida_restapi.common.responses import JsonApiResponse, download_directory, get_file_download_headers
from aiida_restapi.common.session import StorageSessionRoute, run_in_storage_thread
from aiida_restapi.common.types import EntityIdentifier
from aiida_restapi.jsonapi.adapters import JsonApiAdapter as JsonApi
from aiida_restapi.jsonapi.models import aiida, errors
from aiida_restapi.jsonapi.models.aiida import (
    CalcJobOutputDocument,
    PausedProcessesDocument,
    ProcessActionDocument,
    ProcessReportDocument,
    ProcessStatusDocument,
    ProcessStatusResource,
)
from aiida_restapi.models.process import ProcessSubmission
from aiida_restapi.query import CollectionQueryParams, collection_query_params
from aiida_restapi.services import process as service

read_router = APIRouter(prefix='/processes', route_class=StorageSessionRoute)
write_router = APIRouter(prefix='/processes', route_class=StorageSessionRoute)


def _status_document(request: Request, process: orm.ProcessNode) -> dict[str, t.Any]:
    return {
        'links': {'self': str(request.url)},
        'data': {
            'id': str(process.uuid),
            'type': 'process-status',
            'attributes': service.status(process).model_dump(mode='json'),
        },
    }


def _paused_processes_document(
    request: Request,
    processes: list[orm.ProcessNode],
    offset: int,
    limit: int,
) -> dict[str, t.Any]:
    page = processes[offset : offset + limit]
    return {
        'links': {'self': str(request.url)},
        'data': [
            ProcessStatusResource(
                id=str(process.uuid),
                type='process-status',
                attributes=service.status(process),
            ).model_dump(mode='json', exclude_none=True)
            for process in page
        ],
        'meta': {'total': len(processes), 'offset': offset, 'limit': limit},
    }


def _submit_process(request: Request, process: ProcessSubmission) -> dict[str, t.Any]:
    process_node = service.submit(process)
    return JsonApi.resource(
        request,
        process_node.serialize(minimal=True),
        resource_identity='uuid',
        resource_type='nodes',
    )


@write_router.post(
    '',
    response_class=JsonApiResponse,
    response_model=aiida.NodeResourceDocument,
    response_model_exclude_none=True,
    status_code=201,
    responses={
        404: {'model': errors.NonExistentError},
        422: {'model': t.Union[errors.InvalidInputError, errors.InvalidOperationError]},
    },
)
@with_dbenv()
async def submit_process(
    request: Request,
    process: ProcessSubmission,
) -> dict[str, t.Any]:
    """Create and submit an AiiDA process."""
    return await run_in_storage_thread(_submit_process, request, process)


@read_router.get(
    '/{identifier}/dump',
    response_class=FileResponse,
    responses={
        404: {'model': errors.NonExistentError},
        409: {'model': errors.MultipleObjectsError},
        422: {'model': errors.InvalidOperationError},
    },
)
@with_dbenv()
def dump_process(
    identifier: EntityIdentifier,
    directory: t.Annotated[Path, Depends(download_directory, scope='request')],
) -> FileResponse:
    """Download a terminated, sealed process's raw data as a ZIP.

    Uses AiiDA's process dumper to include called subprocesses and their stored
    input/retrieved files. This is not an importable AiiDA archive and does not
    fetch remote files. The read-only operation leaves provenance unchanged.
    """
    path = service.dump(identifier, directory)
    return FileResponse(path, media_type='application/zip', headers=get_file_download_headers(path.name))


@read_router.get(
    '/{identifier}/status',
    response_class=JsonApiResponse,
    response_model=ProcessStatusDocument,
    response_model_exclude_none=True,
    responses={
        404: {'model': errors.NonExistentError},
        422: {'model': errors.InvalidOperationError},
    },
)
@with_dbenv()
def get_process_status(
    request: Request,
    identifier: EntityIdentifier,
) -> dict[str, t.Any]:
    """Return status fields for a process node."""
    process = service.load_process(identifier)
    return _status_document(request, process)


@read_router.get(
    '/{identifier}/children',
    response_class=JsonApiResponse,
    response_model=aiida.LinkCollectionDocument,
    response_model_exclude_none=True,
    responses={
        404: {'model': errors.NonExistentError},
        422: {'model': errors.InvalidOperationError},
    },
)
@with_dbenv()
def get_process_children(
    request: Request,
    identifier: EntityIdentifier,
    query_params: t.Annotated[
        CollectionQueryParams,
        Depends(collection_query_params),
    ],
) -> dict[str, t.Any]:
    """Return direct child processes called by a process."""
    process = service.load_process(identifier)
    return JsonApi.collection(
        request,
        service.children(process, query_params),
        resource_identity='link_id',
        resource_type='links',
        query_params=query_params,
    )


@read_router.get(
    '/{identifier}/inputs',
    response_class=JsonApiResponse,
    response_model=aiida.LinkCollectionDocument,
    response_model_exclude_none=True,
    responses={
        404: {'model': errors.NonExistentError},
        422: {'model': errors.InvalidOperationError},
    },
)
@with_dbenv()
def get_process_inputs(
    request: Request,
    identifier: EntityIdentifier,
    query_params: t.Annotated[
        CollectionQueryParams,
        Depends(collection_query_params),
    ],
) -> dict[str, t.Any]:
    """Return data nodes linked as process inputs."""
    process = service.load_process(identifier)
    return JsonApi.collection(
        request,
        service.inputs(process, query_params),
        resource_identity='link_id',
        resource_type='links',
        query_params=query_params,
    )


@read_router.get(
    '/{identifier}/outputs',
    response_class=JsonApiResponse,
    response_model=aiida.LinkCollectionDocument,
    response_model_exclude_none=True,
    responses={
        404: {'model': errors.NonExistentError},
        422: {'model': errors.InvalidOperationError},
    },
)
@with_dbenv()
def get_process_outputs(
    request: Request,
    identifier: EntityIdentifier,
    query_params: t.Annotated[
        CollectionQueryParams,
        Depends(collection_query_params),
    ],
) -> dict[str, t.Any]:
    """Return data nodes created or returned by a process."""
    process = service.load_process(identifier)
    return JsonApi.collection(
        request,
        service.outputs(process, query_params),
        resource_identity='link_id',
        resource_type='links',
        query_params=query_params,
    )


@read_router.get(
    '/{identifier}/paused',
    response_class=JsonApiResponse,
    response_model=PausedProcessesDocument,
    response_model_exclude_none=True,
    responses={
        404: {'model': errors.NonExistentError},
        422: {'model': errors.InvalidOperationError},
    },
)
@with_dbenv()
def get_paused_processes(
    request: Request,
    identifier: EntityIdentifier,
    offset: t.Annotated[int, Query(ge=0)] = 0,
    limit: t.Annotated[int, Query(ge=1, le=500)] = 100,
) -> dict[str, t.Any]:
    """Return active paused processes in the called process tree."""
    process = service.load_process(identifier)
    return _paused_processes_document(
        request,
        service.paused_descendants(process),
        offset,
        limit,
    )


@read_router.get(
    '/{identifier}/report',
    response_class=JsonApiResponse,
    response_model=ProcessReportDocument,
    response_model_exclude_none=True,
    responses={
        404: {'model': errors.NonExistentError},
        422: {'model': errors.InvalidOperationError},
    },
)
@with_dbenv()
def get_process_report(
    request: Request,
    identifier: EntityIdentifier,
    offset: t.Annotated[int, Query(ge=0)] = 0,
    limit: t.Annotated[int, Query(ge=1, le=500)] = 100,
) -> dict[str, t.Any]:
    """Return report-level logs for a WorkChain subtree or a single process."""
    process = service.load_process(identifier)
    entries = service.report(process)
    return {
        'links': {'self': str(request.url)},
        'data': [entry.model_dump(mode='json', exclude_none=True) for entry in entries[offset : offset + limit]],
        'meta': {'total': len(entries), 'offset': offset, 'limit': limit},
    }


@read_router.get(
    '/calculations/{identifier}/output',
    response_class=JsonApiResponse,
    response_model=CalcJobOutputDocument,
    response_model_exclude_none=True,
    responses={
        404: {'model': errors.NonExistentError},
        422: {'model': errors.InvalidOperationError},
    },
)
@with_dbenv()
def get_calcjob_output(
    request: Request,
    identifier: EntityIdentifier,
    path: t.Annotated[str | None, Query()] = None,
    offset: t.Annotated[int, Query(ge=0)] = 0,
    limit: t.Annotated[int | None, Query(ge=1, le=1024 * 1024)] = None,
) -> dict[str, t.Any]:
    """Return the available CalcJob output, or a requested byte chunk."""
    attributes = service.calculation_output(
        identifier,
        path=path,
        offset=offset,
        limit=limit,
    )
    process = service.load_process(identifier)
    return {
        'links': {'self': str(request.url)},
        'data': {
            'id': str(process.uuid),
            'type': 'calcjob-output',
            'attributes': attributes.model_dump(mode='json', exclude_none=True),
        },
    }


def _action_document(
    request: Request,
    attributes: t.Any,
) -> dict[str, t.Any]:
    return {
        'links': {'self': str(request.url)},
        'data': {
            'id': attributes.process_uuid,
            'type': 'process-action',
            'attributes': attributes.model_dump(mode='json', exclude_none=True),
        },
    }


@write_router.post(
    '/{identifier}/play',
    response_class=JsonApiResponse,
    response_model=ProcessActionDocument,
    response_model_exclude_none=True,
    responses={
        404: {'model': errors.NonExistentError},
        422: {'model': errors.InvalidOperationError},
    },
)
@with_dbenv()
def play_process(request: Request, identifier: EntityIdentifier) -> dict[str, t.Any]:
    """Resume a paused process."""
    return _action_document(
        request,
        service.control_process(identifier, 'play'),
    )


@write_router.post(
    '/{identifier}/pause',
    response_class=JsonApiResponse,
    response_model=ProcessActionDocument,
    response_model_exclude_none=True,
    responses={
        404: {'model': errors.NonExistentError},
        422: {'model': errors.InvalidOperationError},
    },
)
@with_dbenv()
def pause_process(
    request: Request,
    identifier: EntityIdentifier,
) -> dict[str, t.Any]:
    """Pause an active process."""
    return _action_document(
        request,
        service.control_process(identifier, 'pause'),
    )


@write_router.post(
    '/{identifier}/kill',
    response_class=JsonApiResponse,
    response_model=ProcessActionDocument,
    response_model_exclude_none=True,
    responses={
        404: {'model': errors.NonExistentError},
        422: {'model': errors.InvalidOperationError},
    },
)
@with_dbenv()
def kill_process(
    request: Request,
    identifier: EntityIdentifier,
    force: t.Annotated[bool, Query()] = False,
) -> dict[str, t.Any]:
    """Kill an active process, optionally forcing termination."""
    return _action_document(
        request,
        service.control_process(identifier, 'kill', force=force),
    )
