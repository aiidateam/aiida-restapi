"""Declaration of FastAPI router for node comments."""

from __future__ import annotations

import typing as t

from aiida import orm
from aiida.cmdline.utils.decorators import with_dbenv
from fastapi import APIRouter, Depends, Query, Request, Response

from aiida_restapi import query
from aiida_restapi.common.responses import JsonApiResponse, JsonSchemaResponse
from aiida_restapi.common.session import StorageSessionRoute
from aiida_restapi.common.types import EntityIdentifier
from aiida_restapi.jsonapi.adapters import JsonApiAdapter as JsonApi
from aiida_restapi.jsonapi.models import aiida, errors
from aiida_restapi.jsonapi.models.base import JsonApiErrorDocument
from aiida_restapi.models.comment import CreateComment, MutableCommentFields
from aiida_restapi.services.comment import CommentService

metadata_router = APIRouter(prefix='/comments')
read_router = APIRouter(prefix='/comments', route_class=StorageSessionRoute)
write_router = APIRouter(prefix='/comments', route_class=StorageSessionRoute)

service = CommentService()


@metadata_router.get('/schema', response_class=JsonSchemaResponse, response_model=dict[str, t.Any])
async def get_comments_schema(
    which: t.Annotated[t.Literal['read', 'write'], Query(description='Type of schema to retrieve')] = 'read',
) -> dict[str, t.Any]:
    """Get the read or creation schema for AiiDA comments."""
    return (orm.Comment.ReadModel if which == 'read' else CreateComment).model_json_schema()


@metadata_router.get('/projections', response_model=list[str])
async def get_comment_projections() -> list[str]:
    """Get queryable projections for AiiDA comments."""
    return service.get_projections()


@read_router.get(
    '',
    response_class=JsonApiResponse,
    response_model=aiida.CommentCollectionDocument,
    response_model_exclude_none=True,
    responses={422: {'model': JsonApiErrorDocument, 'description': 'Invalid query'}},
)
@with_dbenv()
def get_comments(
    request: Request,
    query_params: t.Annotated[query.CollectionQueryParams, Depends(query.collection_query_params)],
) -> dict[str, t.Any]:
    """Get comments with optional filtering, sorting, and pagination."""
    return JsonApi.collection(
        request,
        service.get_many(query_params),
        resource_identity=orm.Comment.identity_field,
        resource_type='comments',
        query_params=query_params,
    )


@read_router.get(
    '/{identifier}',
    response_class=JsonApiResponse,
    response_model=aiida.CommentResourceDocument,
    response_model_exclude_none=True,
    responses={404: {'model': errors.NonExistentError, 'description': 'Comment not found'}},
)
@with_dbenv()
def get_comment(
    request: Request,
    identifier: EntityIdentifier,
    query_params: t.Annotated[query.ResourceQueryParams, Depends(query.resource_query_params)],
) -> dict[str, t.Any]:
    """Get a comment by PK or UUID."""
    return JsonApi.resource(
        request,
        service.get_one(identifier),
        resource_identity=orm.Comment.identity_field,
        resource_type='comments',
        include=query_params.include,
    )


@read_router.get(
    '/{identifier}/node',
    response_class=JsonApiResponse,
    response_model=aiida.NodeResourceDocument,
    response_model_exclude_none=True,
    responses={404: {'model': errors.NonExistentError, 'description': 'Comment not found'}},
)
@with_dbenv()
def get_comment_node(request: Request, identifier: EntityIdentifier) -> dict[str, t.Any]:
    """Get the node associated with a comment."""
    return JsonApi.resource(
        request,
        service.get_related_one(identifier, orm.Node),
        resource_identity=orm.Node.identity_field,
        resource_type='nodes',
    )


@write_router.post(
    '',
    response_class=JsonApiResponse,
    response_model=aiida.CommentResourceDocument,
    response_model_exclude_none=True,
    responses={
        404: {'model': errors.NonExistentError, 'description': 'Node or default user not found'},
        422: {'model': JsonApiErrorDocument, 'description': 'Invalid comment'},
    },
)
@with_dbenv()
def create_comment(request: Request, model: CreateComment) -> dict[str, t.Any]:
    """Add a comment using the profile's default user."""
    return JsonApi.resource(
        request,
        service.create(model),
        resource_identity=orm.Comment.identity_field,
        resource_type='comments',
    )


@write_router.patch(
    '/{identifier}',
    response_class=JsonApiResponse,
    response_model=aiida.CommentResourceDocument,
    response_model_exclude_none=True,
    responses={
        404: {'model': errors.NonExistentError, 'description': 'Comment not found'},
        422: {'model': JsonApiErrorDocument, 'description': 'Invalid comment content'},
    },
)
@with_dbenv()
def update_comment(request: Request, identifier: EntityIdentifier, fields: MutableCommentFields) -> dict[str, t.Any]:
    """Update a comment's content."""
    return JsonApi.resource(
        request,
        service.update(identifier, fields),
        resource_identity=orm.Comment.identity_field,
        resource_type='comments',
    )


@write_router.delete(
    '/{identifier}',
    status_code=204,
    response_class=Response,
    responses={404: {'model': errors.NonExistentError, 'description': 'Comment not found'}},
)
@with_dbenv()
def delete_comment(identifier: EntityIdentifier) -> Response:
    """Delete a comment."""
    service.delete(identifier)
    return Response(status_code=204)
