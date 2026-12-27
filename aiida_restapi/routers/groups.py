"""Declaration of FastAPI router for groups."""

from __future__ import annotations

import typing as t

from aiida import orm
from aiida.cmdline.utils.decorators import with_dbenv
from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import Response

from aiida_restapi import query
from aiida_restapi.common.responses import JsonApiResponse, JsonSchemaResponse
from aiida_restapi.common.session import StorageSessionRoute
from aiida_restapi.common.types import EntityIdentifier
from aiida_restapi.jsonapi.adapters import JsonApiAdapter as JsonApi
from aiida_restapi.jsonapi.models import errors
from aiida_restapi.jsonapi.models.aiida import (
    GroupCollectionDocument,
    GroupResourceDocument,
    NodeCollectionDocument,
    UserResourceDocument,
)
from aiida_restapi.jsonapi.models.base import JsonApiErrorDocument, JsonApiResourceDocument
from aiida_restapi.models.group import (
    GroupCopy,
    GroupMoveNodes,
    GroupNodeList,
    GroupNodeSelection,
    MutableGroupFields,
)
from aiida_restapi.services.group import GroupService

metadata_router = APIRouter(prefix='/groups')
read_router = APIRouter(prefix='/groups', route_class=StorageSessionRoute)
write_router = APIRouter(prefix='/groups', route_class=StorageSessionRoute)

service = GroupService()


@metadata_router.get(
    '/schema',
    response_class=JsonSchemaResponse,
    response_model=dict[str, t.Any],
    responses={
        422: {'model': errors.RequestValidationError, 'description': 'Validation Error'},
    },
)
async def get_groups_schema(
    which: t.Annotated[
        t.Literal['read', 'write'],
        Query(description='Type of schema to retrieve: "read" or "write"'),
    ] = 'read',
) -> dict[str, t.Any]:
    """Get JSON schema for AiiDA groups."""
    return service.get_schema(which=which)


@metadata_router.get(
    '/projections',
    response_model=list[str],
)
async def get_group_projections() -> list[str]:
    """Get queryable projections for AiiDA groups."""
    return service.get_projections()


@read_router.get(
    '',
    response_class=JsonApiResponse,
    response_model=GroupCollectionDocument,
    response_model_exclude_none=True,
    responses={
        422: {
            'model': t.Union[errors.RequestValidationError, errors.QueryBuilderError],
            'description': 'Validation Error | Query Builder Error',
        },
    },
)
@with_dbenv()
def get_groups(
    request: Request,
    query_params: t.Annotated[
        query.CollectionQueryParams,
        Depends(query.collection_query_params),
    ],
) -> dict[str, t.Any]:
    """Get AiiDA groups with optional filtering, sorting, and/or pagination."""
    results = service.get_many(query_params)
    return JsonApi.collection(
        request,
        results,
        resource_identity=orm.Group.identity_field,
        resource_type='groups',
        query_params=query_params,
    )


@read_router.get(
    '/{identifier}',
    response_class=JsonApiResponse,
    response_model=GroupResourceDocument,
    response_model_exclude_none=True,
    responses={
        404: {'model': errors.NonExistentError, 'description': 'Resource Not Found'},
        409: {'model': errors.MultipleObjectsError, 'description': 'Multiple Resources Found'},
        422: {'model': errors.RequestValidationError, 'description': 'Validation Error'},
    },
)
@with_dbenv()
def get_group(
    request: Request,
    identifier: EntityIdentifier,
    query_params: t.Annotated[
        query.ResourceQueryParams,
        Depends(query.resource_query_params),
    ],
) -> dict[str, t.Any]:
    """Get AiiDA group."""
    result = service.get_one(identifier)
    return JsonApi.resource(
        request,
        result,
        resource_identity=orm.Group.identity_field,
        resource_type='groups',
        include=query_params.include,
    )


@read_router.get(
    '/{identifier}/user',
    response_class=JsonApiResponse,
    response_model=UserResourceDocument,
    response_model_exclude_none=True,
    responses={
        404: {'model': errors.NonExistentError, 'description': 'Resource Not Found'},
        409: {'model': errors.MultipleObjectsError, 'description': 'Multiple Resources Found'},
        422: {'model': errors.RequestValidationError, 'description': 'Validation Error'},
    },
)
@with_dbenv()
def get_group_user(
    request: Request,
    identifier: EntityIdentifier,
) -> dict[str, t.Any]:
    """Get the user associated with a group."""
    user = service.get_related_one(identifier, orm.User)
    return JsonApi.resource(
        request,
        user,
        resource_identity=orm.User.identity_field,
        resource_type='users',
    )


@read_router.get(
    '/{identifier}/nodes',
    response_class=JsonApiResponse,
    response_model=NodeCollectionDocument,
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
def get_group_nodes(
    request: Request,
    identifier: EntityIdentifier,
    query_params: t.Annotated[
        query.CollectionQueryParams,
        Depends(query.collection_query_params),
    ],
) -> dict[str, t.Any]:
    """Get the nodes of a group."""
    nodes = service.get_related_many(identifier, orm.Node, query_params)
    return JsonApi.collection(
        request,
        nodes,
        resource_identity=orm.Node.identity_field,
        resource_type='nodes',
        query_params=query_params,
    )


@read_router.get(
    '/{identifier}/extras',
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
def get_group_extras(
    request: Request,
    identifier: EntityIdentifier,
    query_params: t.Annotated[
        query.ResourceQueryParams,
        Depends(query.resource_query_params),
    ],
) -> dict[str, t.Any]:
    """Get the extras of a group."""
    group = service.load_one(identifier)
    extras = service.get_field(identifier, 'extras')
    return JsonApi.child_resource(
        request,
        extras,
        pid=group.uuid,
        parent_type='groups',
        child_type='extras',
        include=query_params.include,
    )


@write_router.post(
    '/{identifier}/nodes/add',
    response_class=JsonApiResponse,
    response_model=GroupResourceDocument,
    response_model_exclude_none=True,
    responses={
        404: {'model': errors.NonExistentError, 'description': 'Group or node not found'},
        422: {'model': JsonApiErrorDocument, 'description': 'Invalid node selection'},
    },
)
@with_dbenv()
def add_group_nodes(
    request: Request,
    identifier: EntityIdentifier,
    selection: GroupNodeList,
) -> dict[str, t.Any]:
    """Add nodes to a group and report existing membership."""
    group = service.load_one(identifier)
    meta = service.add_nodes(group, selection.nodes)
    return JsonApi.resource(
        request,
        group.serialize(minimal=True),
        resource_identity=orm.Group.identity_field,
        resource_type='groups',
        meta=meta,
    )


@write_router.post(
    '/{identifier}/nodes/remove',
    response_class=JsonApiResponse,
    response_model=GroupResourceDocument,
    response_model_exclude_none=True,
    responses={
        404: {'model': errors.NonExistentError, 'description': 'Group or node not found'},
        422: {'model': JsonApiErrorDocument, 'description': 'Invalid node selection'},
    },
)
@with_dbenv()
def remove_group_nodes(
    request: Request, identifier: EntityIdentifier, selection: GroupNodeSelection
) -> dict[str, t.Any]:
    """Remove selected nodes or all nodes from a group."""
    group = service.load_one(identifier)
    meta = service.remove_nodes(
        group,
        selection.nodes,
        selection.all_nodes,
    )
    return JsonApi.resource(
        request,
        group.serialize(minimal=True),
        resource_identity=orm.Group.identity_field,
        resource_type='groups',
        meta=meta,
    )


@write_router.post(
    '/{identifier}/nodes/move',
    response_class=JsonApiResponse,
    response_model=GroupResourceDocument,
    response_model_exclude_none=True,
    responses={
        404: {'model': errors.NonExistentError, 'description': 'Group or node not found'},
        422: {'model': JsonApiErrorDocument, 'description': 'Invalid node selection'},
    },
)
@with_dbenv()
def move_group_nodes(
    request: Request,
    identifier: EntityIdentifier,
    selection: GroupMoveNodes,
) -> dict[str, t.Any]:
    """Move source members to another group, reporting partial selections."""
    group = service.load_one(identifier)
    meta = service.move_nodes(
        group,
        selection.target,
        selection.nodes,
        selection.all_nodes,
    )
    return JsonApi.resource(
        request,
        group.serialize(minimal=True),
        resource_identity=orm.Group.identity_field,
        resource_type='groups',
        meta=meta,
    )


@write_router.post(
    '/{identifier}/copy',
    response_class=JsonApiResponse,
    response_model=GroupResourceDocument,
    response_model_exclude_none=True,
    responses={
        404: {'model': errors.NonExistentError, 'description': 'Source group not found'},
        409: {'model': JsonApiErrorDocument, 'description': 'Destination label is ambiguous or conflicts'},
        422: {'model': JsonApiErrorDocument, 'description': 'Invalid destination label'},
    },
)
@with_dbenv()
def copy_group(
    request: Request,
    identifier: EntityIdentifier,
    destination: GroupCopy,
) -> dict[str, t.Any]:
    """Copy group membership to a new or existing group."""
    result = service.copy(
        service.load_one(identifier),
        destination.label,
    )
    return JsonApi.resource(
        request,
        result,
        resource_identity=orm.Group.identity_field,
        resource_type='groups',
    )


@write_router.post(
    '',
    response_class=JsonApiResponse,
    response_model=GroupResourceDocument,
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
def create_group(
    request: Request,
    group_model: orm.Group.WriteModel,
) -> dict[str, t.Any]:
    """Create new AiiDA group."""
    result = service.add(group_model)
    return JsonApi.resource(
        request,
        result,
        resource_identity=orm.Group.identity_field,
        resource_type='groups',
    )


@write_router.patch(
    '/{identifier}',
    response_class=JsonApiResponse,
    response_model=GroupResourceDocument,
    response_model_exclude_none=True,
    responses={
        404: {'model': errors.NonExistentError, 'description': 'Group not found'},
        409: {'model': JsonApiErrorDocument, 'description': 'Group label already exists'},
        422: {'model': JsonApiErrorDocument, 'description': 'Invalid mutable fields'},
    },
)
@with_dbenv()
def update_group(
    request: Request,
    identifier: EntityIdentifier,
    fields: MutableGroupFields,
) -> dict[str, t.Any]:
    """Update a group's label, description, and/or extras."""
    result = service.update(service.load_one(identifier), fields)
    return JsonApi.resource(
        request,
        result,
        resource_identity=orm.Group.identity_field,
        resource_type='groups',
    )


@write_router.delete(
    '/{identifier}',
    status_code=204,
    response_class=Response,
    responses={404: {'model': errors.NonExistentError, 'description': 'Group not found'}},
)
@with_dbenv()
def delete_group(identifier: EntityIdentifier) -> Response:
    """Delete a group without deleting its nodes."""
    service.delete(service.load_one(identifier))
    return Response(status_code=204)
