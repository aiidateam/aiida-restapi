"""Declaration of FastAPI router for users."""

from __future__ import annotations

import typing as t

from aiida import orm
from aiida.cmdline.utils.decorators import with_dbenv
from aiida.common.exceptions import NotExistent
from fastapi import APIRouter, Depends, Query, Request

from aiida_restapi import query
from aiida_restapi.common.responses import JsonApiResponse, JsonSchemaResponse
from aiida_restapi.jsonapi.adapters import JsonApiAdapter as JsonApi
from aiida_restapi.jsonapi.models import errors
from aiida_restapi.jsonapi.models.aiida import UserCollectionDocument, UserResourceDocument
from aiida_restapi.services.entity import EntityService

read_router = APIRouter(prefix='/users')
write_router = APIRouter(prefix='/users')

service = EntityService[orm.User, orm.User.ReadModel](orm.User)


@read_router.get(
    '/schema',
    response_class=JsonSchemaResponse,
    response_model=dict[str, t.Any],
    responses={
        422: {'model': errors.RequestValidationError, 'description': 'Validation Error'},
    },
)
async def get_users_schema(
    which: t.Annotated[
        t.Literal['read', 'write'],
        Query(description='Type of schema to retrieve: "read" or "write"'),
    ] = 'read',
) -> dict[str, t.Any]:
    """Get JSON schema for AiiDA users."""
    return service.get_schema(which=which)


@read_router.get(
    '/projections',
    response_model=list[str],
)
async def get_user_projections() -> list[str]:
    """Get queryable projections for AiiDA users."""
    return service.get_projections()


@read_router.get(
    '',
    response_class=JsonApiResponse,
    response_model=UserCollectionDocument,
    response_model_exclude_none=True,
    responses={
        422: {
            'model': t.Union[errors.RequestValidationError, errors.QueryBuilderError],
            'description': 'Validation Error | Query Builder Error',
        },
    },
)
@with_dbenv()
async def get_users(
    request: Request,
    query_params: t.Annotated[
        query.CollectionQueryParams,
        Depends(query.collection_query_params),
    ],
) -> dict[str, t.Any]:
    """Get AiiDA users with optional filtering, sorting, and/or pagination."""
    results = service.get_many(query_params)
    return JsonApi.collection(
        request,
        results,
        resource_identity=orm.User.identity_field,
        resource_type='users',
        query_params=query_params,
    )


@read_router.get(
    '/default',
    response_class=JsonApiResponse,
    response_model=UserResourceDocument,
    response_model_exclude_none=True,
    responses={
        404: {'model': errors.NonExistentError, 'description': 'Default User Not Found'},
    },
)
@with_dbenv()
async def get_default_user(request: Request) -> dict[str, t.Any]:
    """Get the default User for the active AiiDA profile."""
    user = orm.User.collection.get_default()
    if user is None:
        raise NotExistent('The active AiiDA profile has no default User.')
    available_computers = (
        orm.QueryBuilder()
        .append(
            orm.Computer,
            tag='computer',
            project='uuid',
        )
        .append(
            orm.AuthInfo,
            with_computer='computer',
            filters={'enabled': {'==': True}},
            tag='authinfo',
            project='id',
        )
        .append(
            orm.User,
            with_authinfo='authinfo',
            filters={'id': {'==': user.pk}},
            tag='user',
            project='id',
        )
        .dict()
    )
    available_computer_uuids = [row['computer']['uuid'] for row in available_computers]
    result = service.get_one(user.pk)
    return JsonApi.resource(
        request,
        result,
        resource_identity=orm.User.identity_field,
        resource_type='users',
        meta={'available_computer_uuids': available_computer_uuids},
    )


@read_router.get(
    '/{identifier}',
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
async def get_user(
    request: Request,
    identifier: int,
    query_params: t.Annotated[
        query.ResourceQueryParams,
        Depends(query.resource_query_params),
    ],
) -> dict[str, t.Any]:
    """Get AiiDA user."""
    result = service.get_one(identifier)
    return JsonApi.resource(
        request,
        result,
        resource_identity=orm.User.identity_field,
        resource_type='users',
        include=query_params.include,
    )


@write_router.post(
    '',
    response_model=UserResourceDocument,
    response_class=JsonApiResponse,
    response_model_exclude_none=True,
    responses={
        403: {'model': errors.StoringNotAllowedError, 'description': 'Storing Not Allowed'},
        422: {
            'model': t.Union[errors.RequestValidationError, errors.InvalidInputError],
            'description': 'Validation Error | Invalid Input',
        },
    },
)
@with_dbenv()
async def create_user(
    request: Request,
    user_model: orm.User.WriteModel,
) -> dict[str, t.Any]:
    """Create new AiiDA user."""
    result = service.add(user_model)
    return JsonApi.resource(
        request,
        result,
        resource_identity=orm.User.identity_field,
        resource_type='users',
    )
