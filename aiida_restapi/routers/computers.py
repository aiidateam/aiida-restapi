"""Declaration of FastAPI router for computers."""

from __future__ import annotations

import typing as t
from inspect import unwrap

import yaml
from aiida import orm
from aiida.cmdline.utils.decorators import with_dbenv
from fastapi import APIRouter, Depends, Query, Request, Response
from fastapi.exceptions import RequestValidationError

from aiida_restapi import query
from aiida_restapi.common.exceptions import InvalidRequestError
from aiida_restapi.common.responses import JsonApiResponse, JsonSchemaResponse, get_file_download_headers
from aiida_restapi.common.session import StorageSessionRoute, run_in_storage_thread
from aiida_restapi.common.types import EntityIdentifier
from aiida_restapi.jsonapi.adapters import JsonApiAdapter as JsonApi
from aiida_restapi.jsonapi.errors import jsonapi_error
from aiida_restapi.jsonapi.models import errors
from aiida_restapi.jsonapi.models.aiida import (
    ComputerCollectionDocument,
    ComputerConfigurationDocument,
    ComputerConfigurationInputDocument,
    ComputerResourceDocument,
    ComputerTestDocument,
)
from aiida_restapi.jsonapi.models.base import JsonApiErrorDocument, JsonApiResourceDocument
from aiida_restapi.models.computer import DuplicateComputerFields, MutableComputerFields
from aiida_restapi.services import diagnostics
from aiida_restapi.services.computer import ComputerService

metadata_router = APIRouter(prefix='/computers')
read_router = APIRouter(prefix='/computers', route_class=StorageSessionRoute)
write_router = APIRouter(prefix='/computers', route_class=StorageSessionRoute)

service = ComputerService()


def handle_request_validation_errors(request: Request, exception: RequestValidationError) -> JsonApiResponse | None:
    """Avoid reflecting potentially sensitive computer request values in validation errors."""
    endpoint = getattr(request.scope.get('route'), 'endpoint', None)
    if not callable(endpoint):
        return None
    endpoint = unwrap(endpoint)
    if endpoint is unwrap(configure_computer):
        return jsonapi_error(
            request,
            InvalidRequestError('Invalid Computer configuration request. Check the supported options and types.'),
            422,
        )
    if endpoint in (unwrap(duplicate_computer), unwrap(update_computer)):
        return jsonapi_error(
            request,
            InvalidRequestError('Invalid Computer request. Check the supported fields and types.'),
            422,
        )
    return None


@metadata_router.get(
    '/schema',
    response_class=JsonSchemaResponse,
    response_model=dict[str, t.Any],
    responses={
        422: {'model': errors.RequestValidationError, 'description': 'Validation Error'},
    },
)
async def get_computers_schema(
    which: t.Annotated[
        t.Literal['read', 'write'],
        Query(description='Type of schema to retrieve: "read" or "write"'),
    ] = 'read',
) -> dict[str, t.Any]:
    """Get JSON schema for AiiDA computers."""
    return service.get_schema(which=which)


@metadata_router.get(
    '/projections',
    response_model=list[str],
)
async def get_computer_projections() -> list[str]:
    """Get queryable projections for AiiDA computers."""
    return service.get_projections()


@read_router.get(
    '',
    response_model=ComputerCollectionDocument,
    response_class=JsonApiResponse,
    response_model_exclude_none=True,
    responses={
        422: {
            'model': t.Union[errors.RequestValidationError, errors.QueryBuilderError],
            'description': 'Validation Error | Query Builder Error',
        },
    },
)
@with_dbenv()
def get_computers(
    request: Request,
    query_params: t.Annotated[
        query.CollectionQueryParams,
        Depends(query.collection_query_params),
    ],
) -> dict[str, t.Any]:
    """Get AiiDA computers with optional filtering, sorting, and/or pagination."""
    results = service.get_many(query_params)
    return JsonApi.collection(
        request,
        results,
        resource_identity=orm.Computer.identity_field,
        resource_type='computers',
        query_params=query_params,
    )


@read_router.get(
    '/{identifier}',
    response_class=JsonApiResponse,
    response_model=ComputerResourceDocument,
    response_model_exclude_none=True,
    responses={
        404: {'model': errors.NonExistentError, 'description': 'Resource Not Found'},
        409: {'model': errors.MultipleObjectsError, 'description': 'Multiple Resources Found'},
        422: {'model': errors.RequestValidationError, 'description': 'Validation Error'},
    },
)
@with_dbenv()
def get_computer(
    request: Request,
    identifier: EntityIdentifier,
    query_params: t.Annotated[
        query.ResourceQueryParams,
        Depends(query.resource_query_params),
    ],
) -> dict[str, t.Any]:
    """Get AiiDA computer."""
    result = service.get_one(identifier)
    return JsonApi.resource(
        request,
        result,
        resource_identity=orm.Computer.identity_field,
        resource_type='computers',
        include=query_params.include,
    )


@read_router.get(
    '/{identifier}/metadata',
    response_class=JsonApiResponse,
    response_model=JsonApiResourceDocument,
    response_model_exclude_none=True,
    responses={
        404: {'model': errors.NonExistentError, 'description': 'Resource Not Found'},
        409: {'model': errors.MultipleObjectsError, 'description': 'Multiple Resources Found'},
        422: {
            'model': t.Union[errors.RequestValidationError, errors.QueryBuilderError],
            'description': 'Validation Error | Query Builder Error',
        },
    },
)
@with_dbenv()
def get_computer_metadata(
    request: Request,
    identifier: EntityIdentifier,
    query_params: t.Annotated[
        query.ResourceQueryParams,
        Depends(query.resource_query_params),
    ],
) -> dict[str, t.Any]:
    """Get metadata of an AiiDA computer."""
    computer = service.load_one(identifier)
    metadata = service.get_field(identifier, 'metadata')
    return JsonApi.child_resource(
        request,
        metadata,
        pid=computer.uuid,
        parent_type='computers',
        child_type='metadata',
        include=query_params.include,
    )


@read_router.get(
    '/{identifier}/configuration',
    response_class=JsonApiResponse,
    response_model=ComputerConfigurationDocument,
    response_model_exclude_none=True,
    responses={
        404: {'model': errors.NonExistentError, 'description': 'Computer or default user not found'},
        422: {'model': errors.RequestValidationError, 'description': 'Validation Error'},
    },
)
@with_dbenv()
def get_computer_configuration(identifier: EntityIdentifier) -> dict[str, t.Any]:
    """Get non-sensitive Computer configuration status for the default user."""
    computer = service.load_one(identifier)
    return {
        'data': {
            'type': 'computer-configuration',
            'id': computer.uuid,
            'attributes': service.configuration_status(computer),
        }
    }


@read_router.get(
    '/{identifier}/export/setup',
    response_class=Response,
    responses={
        200: {'content': {'application/yaml': {}}, 'description': 'Computer setup in YAML'},
        404: {'model': errors.NonExistentError, 'description': 'Computer not found'},
        422: {'model': errors.RequestValidationError, 'description': 'Validation Error'},
    },
)
@with_dbenv()
def export_computer_setup(identifier: EntityIdentifier) -> Response:
    """Download the CLI-compatible computer setup without authentication configuration."""
    computer = service.load_one(identifier)
    content = yaml.safe_dump(service.export_setup(computer), sort_keys=False)
    return Response(
        content,
        media_type='application/yaml',
        headers=get_file_download_headers(f'{computer.uuid}-setup.yaml'),
    )


@write_router.post(
    '/{identifier}/test',
    response_class=JsonApiResponse,
    response_model=ComputerTestDocument,
    response_model_exclude_none=True,
    responses={
        404: {'model': errors.NonExistentError, 'description': 'Computer or default user configuration not found'},
        422: {'model': errors.RequestValidationError, 'description': 'Unsupported or disabled Computer configuration'},
        503: {'description': 'Diagnostic capacity exhausted'},
    },
)
@with_dbenv()
async def test_computer(request: Request, identifier: EntityIdentifier) -> dict[str, t.Any]:
    """Run connection, shell, scheduler, username, and temporary-file transfer checks."""
    computer_uuid = await run_in_storage_thread(service.prepare_diagnostics, identifier)
    attributes = await diagnostics.run_diagnostics(request.app.state.profile_name, computer_uuid, 'computer')
    return {'data': {'type': 'computer-test', 'id': computer_uuid, 'attributes': attributes}}


@write_router.post(
    '/{identifier}/enable',
    status_code=204,
    response_class=Response,
    responses={404: {'model': errors.NonExistentError, 'description': 'Computer, user, or configuration not found'}},
)
@with_dbenv()
def enable_computer(identifier: EntityIdentifier, user: t.Annotated[int | None, Query(ge=1)] = None) -> Response:
    """Enable an existing computer configuration for a user, defaulting to the profile user."""
    service.set_enabled(service.load_one(identifier), True, user)
    return Response(status_code=204)


@write_router.post(
    '/{identifier}/disable',
    status_code=204,
    response_class=Response,
    responses={404: {'model': errors.NonExistentError, 'description': 'Computer, user, or configuration not found'}},
)
@with_dbenv()
def disable_computer(identifier: EntityIdentifier, user: t.Annotated[int | None, Query(ge=1)] = None) -> Response:
    """Disable an existing computer configuration for a user, defaulting to the profile user."""
    service.set_enabled(service.load_one(identifier), False, user)
    return Response(status_code=204)


@write_router.post(
    '/{identifier}/duplicate',
    response_class=JsonApiResponse,
    response_model=ComputerResourceDocument,
    response_model_exclude_none=True,
    responses={
        404: {'model': errors.NonExistentError, 'description': 'Computer not found'},
        409: {'model': JsonApiErrorDocument, 'description': 'Computer label already exists'},
        422: {'model': errors.RequestValidationError, 'description': 'Invalid computer setup'},
    },
)
@with_dbenv()
def duplicate_computer(
    request: Request,
    identifier: EntityIdentifier,
    fields: DuplicateComputerFields,
) -> dict[str, t.Any]:
    """Duplicate a computer's setup with optional overrides, without copying authentication."""
    result = service.duplicate(service.load_one(identifier), fields)
    return JsonApi.resource(
        request,
        result,
        resource_identity=orm.Computer.identity_field,
        resource_type='computers',
    )


@write_router.post(
    '',
    response_class=JsonApiResponse,
    response_model=ComputerResourceDocument,
    response_model_exclude_none=True,
    responses={
        403: {'model': errors.StoringNotAllowedError, 'description': 'Storing Not Allowed'},
        422: {
            'model': t.Union[errors.RequestValidationError, errors.InvalidInputError],
            'description': 'Validation Error | Invalid Input Error',
        },
    },
)
@with_dbenv()
def create_computer(
    request: Request,
    computer_model: orm.Computer.WriteModel,
) -> dict[str, t.Any]:
    """Create new AiiDA computer."""
    result = service.add(computer_model)
    return JsonApi.resource(
        request,
        result,
        resource_identity=orm.Computer.identity_field,
        resource_type='computers',
    )


@write_router.patch(
    '/{identifier}',
    response_class=JsonApiResponse,
    response_model=ComputerResourceDocument,
    response_model_exclude_none=True,
    responses={
        404: {'model': errors.NonExistentError, 'description': 'Computer not found'},
        409: {'model': JsonApiErrorDocument, 'description': 'Computer label already exists'},
        422: {'model': errors.RequestValidationError, 'description': 'Invalid mutable fields'},
    },
)
@with_dbenv()
def update_computer(
    request: Request,
    identifier: EntityIdentifier,
    fields: MutableComputerFields,
) -> dict[str, t.Any]:
    """Update a computer's label and/or description."""
    result = service.update(service.load_one(identifier), fields)
    return JsonApi.resource(
        request,
        result,
        resource_identity=orm.Computer.identity_field,
        resource_type='computers',
    )


@write_router.patch(
    '/{identifier}/configuration',
    response_class=JsonApiResponse,
    response_model=ComputerConfigurationDocument,
    response_model_exclude_none=True,
    responses={
        404: {'model': errors.NonExistentError, 'description': 'Computer or default user not found'},
        409: {'model': JsonApiErrorDocument, 'description': 'Computer configuration presence changed'},
        422: {'model': errors.RequestValidationError, 'description': 'Invalid Computer configuration'},
    },
)
@with_dbenv()
def configure_computer(
    identifier: EntityIdentifier,
    document: ComputerConfigurationInputDocument,
) -> dict[str, t.Any]:
    """Partially configure the Computer for the default user without returning authentication parameters."""
    computer = service.load_one(identifier)
    if document.data.id != computer.uuid:
        raise InvalidRequestError('Configuration resource ID must match the Computer UUID.')
    expected_configured = document.data.meta.expected_configured if document.data.meta is not None else None
    attributes = service.configure(computer, document.data.attributes, expected_configured)
    return {
        'data': {
            'type': 'computer-configuration',
            'id': computer.uuid,
            'attributes': attributes,
        }
    }


@write_router.delete(
    '/{identifier}',
    status_code=204,
    response_class=Response,
    responses={
        404: {'model': errors.NonExistentError, 'description': 'Computer not found'},
        409: {'model': JsonApiErrorDocument, 'description': 'Computer has associated nodes'},
    },
)
@with_dbenv()
def delete_computer(identifier: EntityIdentifier) -> Response:
    """Delete a computer only when no nodes are associated with it."""
    service.delete(service.load_one(identifier))
    return Response(status_code=204)
