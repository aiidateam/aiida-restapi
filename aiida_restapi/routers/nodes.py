"""Declaration of FastAPI router for nodes."""

from __future__ import annotations

import json
import shutil
import typing as t
from pathlib import Path

import pydantic as pdt
from aiida import orm
from aiida.cmdline.utils.decorators import with_dbenv
from aiida.common import exceptions as aiida_exceptions
from fastapi import APIRouter, Body, Depends, Form, Query, Request, UploadFile
from fastapi import exceptions as fastapi_exceptions
from fastapi.responses import FileResponse, Response, StreamingResponse
from typing_extensions import TypeAlias

from aiida_restapi import query
from aiida_restapi.common import exceptions as restapi_exceptions
from aiida_restapi.common.responses import (
    JsonApiResponse,
    JsonSchemaResponse,
    download_directory,
    get_file_download_headers,
)
from aiida_restapi.common.session import StorageSessionRoute
from aiida_restapi.common.types import EntityIdentifier
from aiida_restapi.jsonapi.adapters import JsonApiAdapter as JsonApi
from aiida_restapi.jsonapi.errors import jsonapi_error
from aiida_restapi.jsonapi.models import aiida, errors
from aiida_restapi.jsonapi.models.base import JsonApiErrorDocument, JsonApiResourceDocument
from aiida_restapi.models.node import (
    NodeDeletionConfirmation,
    NodeDeletionPreview,
    NodeModelRegistry,
    NodeStatistics,
    NodeType,
)
from aiida_restapi.profiles import profile_api_path
from aiida_restapi.services.node import NodeService

metadata_router = APIRouter(prefix='/nodes')
read_router = APIRouter(prefix='/nodes', route_class=StorageSessionRoute)
write_router = APIRouter(prefix='/nodes', route_class=StorageSessionRoute)

service = NodeService()

model_registry = NodeModelRegistry()


if t.TYPE_CHECKING:
    # Dummy type for static analysis
    NodeAttributesModelUnion: TypeAlias = pdt.BaseModel
    NodeConstructorModelUnion: TypeAlias = pdt.BaseModel
else:
    # The real discriminated unions built at runtime
    NodeAttributesModelUnion = model_registry.WriteModelUnion
    NodeConstructorModelUnion = model_registry.ConstructorModelUnion


def handle_request_validation_errors(
    request: Request,
    exception: fastapi_exceptions.RequestValidationError,
) -> JsonApiResponse | None:
    """Handle special request validation errors cases for node routes.

    :param request: The request that caused the validation error.
    :type request: Request
    :param exception: The validation error exception.
    :type exception: fastapi_exceptions.RequestValidationError
    :return: A JSON response containing the error in JSON:API format.
    :rtype: JsonApiResponse
    """
    if request.method == 'POST' and '/nodes' in request.url.path:
        body = getattr(exception, 'body', None)
        if isinstance(body, dict):
            try:
                which = 'constructor' if request.url.path.endswith('/constructor') else None
                model_registry.get_post_model_from_payload(body, which)  # type: ignore[arg-type]
            except aiida_exceptions.UnsupportedSchemaError as unsupported:
                return jsonapi_error(request, unsupported, 422)
            except ValueError:
                pass
    return None


@metadata_router.get(
    '/schema',
    response_class=JsonSchemaResponse,
    response_model=dict[str, t.Any],
    responses={
        422: {
            'model': t.Union[errors.InvalidNodeTypeError, errors.SchemaNotSupported],
            'description': 'Invalid Node Type | Schema Not Supported',
        },
    },
)
async def get_nodes_schema(
    node_type: t.Annotated[
        str | None,
        Query(
            description='The AiiDA node type string.',
            alias='type',
        ),
    ] = None,
    which: t.Annotated[
        t.Literal['read', 'write', 'constructor'],
        Query(description='Type of schema to retrieve'),
    ] = 'read',
) -> dict[str, t.Any]:
    """Get JSON schema for the base AiiDA node 'read' model."""
    if not node_type:
        Model = orm.Node.ReadModel if which == 'read' else orm.Node.WriteModel
    else:
        Model = model_registry.get_model(node_type, which)
        if not Model:
            raise restapi_exceptions.SchemaNotSupported(f"'{node_type}' does not support {which} schema")
    return Model.model_json_schema()


@metadata_router.get(
    '/projections',
    response_model=list[str],
    responses={
        422: {'model': errors.InvalidNodeTypeError, 'description': 'Invalid Node Type'},
    },
)
async def get_node_projections(
    node_type: t.Annotated[
        str | None,
        Query(
            description='The AiiDA node type string.',
            alias='type',
        ),
    ] = None,
) -> list[str]:
    """Get queryable projections for AiiDA nodes."""
    return service.get_projections(node_type)


@read_router.get(
    '/statistics',
    response_model=NodeStatistics,
    responses={
        422: {'model': errors.RequestValidationError, 'description': 'Validation Error'},
    },
)
@with_dbenv()
def get_nodes_statistics(user: int | None = None) -> dict[str, t.Any]:
    """Get node statistics."""

    from aiida.manage import get_manager

    backend = get_manager().get_profile_storage()
    return backend.query().get_creation_statistics(user_pk=user)


@metadata_router.get('/download-formats')
async def get_nodes_download_formats() -> dict[str, t.Any]:
    """Get download formats for AiiDA nodes."""
    return service.get_download_formats()


@read_router.get(
    '',
    response_class=JsonApiResponse,
    response_model=aiida.NodeCollectionDocument,
    response_model_exclude_none=True,
    responses={
        422: {
            'model': t.Union[errors.RequestValidationError, errors.QueryBuilderError],
            'description': 'Validation Error | Query Builder Error',
        },
    },
)
@with_dbenv()
def get_nodes(
    request: Request,
    query_params: t.Annotated[
        query.CollectionQueryParams,
        Depends(query.collection_query_params),
    ],
) -> dict[str, t.Any]:
    """Get AiiDA nodes with optional filtering, sorting, and/or pagination."""
    results = service.get_many(query_params)
    return JsonApi.collection(
        request,
        results,
        resource_identity=orm.Node.identity_field,
        resource_type='nodes',
        query_params=query_params,
    )


@metadata_router.get(
    '/types',
    response_model=list[NodeType],
)
async def get_node_types(request: Request) -> list:
    """Get all node types in machine-actionable format."""
    api_prefix = request.app.state.api_path
    return [
        {
            'label': model_registry.get_node_class_name(node_type),
            'node_type': node_type,
            'projections': f'{api_prefix}/nodes/projections?type={node_type}',
            'node_schema': f'{api_prefix}/nodes/schema?type={node_type}',
        }
        for node_type in sorted(model_registry.get_node_types(), key=model_registry.get_node_class_name)
    ]


@read_router.get(
    '/{identifier}',
    response_class=JsonApiResponse,
    response_model=aiida.NodeResourceDocument,
    response_model_exclude_none=True,
    responses={
        404: {'model': errors.NonExistentError, 'description': 'Resource Not Found'},
        409: {'model': errors.MultipleObjectsError, 'description': 'Multiple Resources Found'},
        422: {'model': errors.RequestValidationError, 'description': 'Validation Error'},
    },
)
@with_dbenv()
def get_node(
    request: Request,
    identifier: EntityIdentifier,
    query_params: t.Annotated[
        query.ResourceQueryParams,
        Depends(query.resource_query_params),
    ],
) -> dict[str, t.Any]:
    """Get AiiDA node."""
    result = service.get_one(identifier)
    return JsonApi.resource(
        request,
        result,
        resource_identity=orm.Node.identity_field,
        resource_type='nodes',
        include=query_params.include,
    )


@read_router.get(
    '/{identifier}/user',
    response_class=JsonApiResponse,
    response_model=aiida.UserResourceDocument,
    response_model_exclude_none=True,
    responses={
        404: {'model': errors.NonExistentError, 'description': 'Resource Not Found'},
        409: {'model': errors.MultipleObjectsError, 'description': 'Multiple Resources Found'},
        422: {'model': errors.RequestValidationError, 'description': 'Validation Error'},
    },
)
@with_dbenv()
def get_node_user(
    request: Request,
    identifier: EntityIdentifier,
) -> dict[str, t.Any]:
    """Get the user associated with a node."""
    user = service.get_related_one(identifier, orm.User)
    return JsonApi.resource(
        request,
        user,
        resource_identity=orm.User.identity_field,
        resource_type='users',
    )


@read_router.get(
    '/{identifier}/computer',
    response_class=JsonApiResponse,
    response_model=aiida.ComputerResourceDocument,
    response_model_exclude_none=True,
    responses={
        404: {'model': errors.NonExistentError, 'description': 'Resource Not Found'},
        409: {'model': errors.MultipleObjectsError, 'description': 'Multiple Resources Found'},
        422: {'model': errors.RequestValidationError, 'description': 'Validation Error'},
    },
)
@with_dbenv()
def get_node_computer(
    request: Request,
    identifier: EntityIdentifier,
) -> dict[str, t.Any]:
    """Get the computer associated with a node."""
    computer = service.get_related_one(identifier, orm.Computer)
    return JsonApi.resource(
        request,
        computer,
        resource_identity=orm.Computer.identity_field,
        resource_type='computers',
    )


@read_router.get(
    '/{identifier}/groups',
    response_class=JsonApiResponse,
    response_model=aiida.GroupCollectionDocument,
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
def get_node_groups(
    request: Request,
    identifier: EntityIdentifier,
    query_params: t.Annotated[
        query.CollectionQueryParams,
        Depends(query.collection_query_params),
    ],
) -> dict[str, t.Any]:
    """Get the groups of a node."""
    groups = service.get_related_many(identifier, orm.Group, query_params)
    return JsonApi.collection(
        request,
        groups,
        resource_identity=orm.Group.identity_field,
        resource_type='groups',
        query_params=query_params,
    )


@read_router.get(
    '/{identifier}/comments',
    response_class=JsonApiResponse,
    response_model=aiida.CommentCollectionDocument,
    response_model_exclude_none=True,
    responses={
        404: {'model': errors.NonExistentError, 'description': 'Node not found'},
        422: {'model': JsonApiErrorDocument, 'description': 'Invalid query'},
    },
)
@with_dbenv()
def get_node_comments(
    request: Request,
    identifier: EntityIdentifier,
    query_params: t.Annotated[query.CollectionQueryParams, Depends(query.collection_query_params)],
) -> dict[str, t.Any]:
    """Get the comments associated with a node."""
    service.load_one(identifier)
    return JsonApi.collection(
        request,
        service.get_related_many(identifier, orm.Comment, query_params),
        resource_identity=orm.Comment.identity_field,
        resource_type='comments',
        query_params=query_params,
    )


@read_router.get(
    '/{identifier}/attributes',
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
def get_node_attributes(
    request: Request,
    identifier: EntityIdentifier,
    query_params: t.Annotated[
        query.ResourceQueryParams,
        Depends(query.resource_query_params),
    ],
) -> dict[str, t.Any]:
    """Get the attributes of a node."""
    node = service.load_one(identifier)
    attributes = service.get_field(identifier, 'attributes')
    return JsonApi.child_resource(
        request,
        attributes,
        pid=node.uuid,
        parent_type='nodes',
        child_type='attributes',
        include=query_params.include,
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
def get_node_extras(
    request: Request,
    identifier: EntityIdentifier,
    query_params: t.Annotated[
        query.ResourceQueryParams,
        Depends(query.resource_query_params),
    ],
) -> dict[str, t.Any]:
    """Get the extras of a node."""
    node = service.load_one(identifier)
    extras = service.get_field(identifier, 'extras')
    return JsonApi.child_resource(
        request,
        extras,
        pid=node.uuid,
        parent_type='nodes',
        child_type='extras',
        include=query_params.include,
    )


@read_router.get(
    '/{identifier}/links',
    response_class=JsonApiResponse,
    response_model=aiida.LinkCollectionDocument,
    response_model_exclude_none=True,
    responses={
        404: {'model': errors.NonExistentError, 'description': 'Resource Not Found'},
        409: {'model': errors.MultipleObjectsError, 'description': 'Multiple Resources Found'},
        422: {'model': errors.RequestValidationError, 'description': 'Validation Error'},
    },
)
@with_dbenv()
def get_node_links(
    request: Request,
    identifier: EntityIdentifier,
    direction: t.Annotated[
        t.Literal['incoming', 'outgoing'],
        Query(description='Specify whether to retrieve incoming or outgoing links.'),
    ],
    query_params: t.Annotated[
        query.CollectionQueryParams,
        Depends(query.collection_query_params),
    ],
) -> dict[str, t.Any]:
    """Get the incoming/outgoing links of a node."""
    links = service.get_links(identifier, direction, query_params)
    return JsonApi.collection(
        request,
        links,
        resource_identity='link_id',
        resource_type='links',
        query_params=query_params,
    )


@read_router.get(
    '/{identifier}/repo/metadata',
    response_class=JsonApiResponse,
    response_model=JsonApiResourceDocument,
    response_model_exclude_none=True,
    responses={
        404: {'model': errors.NonExistentError, 'description': 'Resource Not Found'},
        409: {'model': errors.MultipleObjectsError, 'description': 'Multiple Resources Found'},
        422: {'model': errors.RequestValidationError, 'description': 'Validation Error'},
    },
)
@with_dbenv()
def get_node_repo_file_metadata(
    request: Request,
    identifier: EntityIdentifier,
    query_params: t.Annotated[
        query.ResourceQueryParams,
        Depends(query.resource_query_params),
    ],
) -> dict[str, t.Any]:
    """Get the repository file metadata of a node."""
    node = service.load_one(identifier)
    metadata = service.get_repository_metadata(identifier, profile_api_path(request))
    return JsonApi.child_resource(
        request,
        metadata,
        pid=node.uuid,
        parent_type='nodes',
        child_type='repo-metadata',
        include=query_params.include,
    )


def stream_bytes(content: bytes) -> t.Generator[bytes, None, None]:
    for offset in range(0, len(content), 64 * 1024):
        yield content[offset : offset + 64 * 1024]


@read_router.get(
    '/{identifier}/repo/contents',
    response_class=StreamingResponse,
    responses={
        404: {'model': errors.NonExistentError, 'description': 'Resource Not Found'},
        409: {'model': errors.MultipleObjectsError, 'description': 'Multiple Resources Found'},
        422: {'model': errors.RequestValidationError, 'description': 'Validation Error'},
    },
)
@with_dbenv()
def get_node_repo_file_contents(
    identifier: EntityIdentifier,
    directory: t.Annotated[Path, Depends(download_directory, scope='request')],
    filename: t.Annotated[
        str | None,
        Query(description='Filename of repository content to retrieve'),
    ] = None,
) -> Response:
    """Get the repository contents of a node."""
    node = service.load_one(identifier)
    repo = node.base.repository

    if filename:
        path = directory / 'repository-content'
        with repo.open(filename, mode='rb') as source, path.open('wb') as target:
            shutil.copyfileobj(source, target, length=1024 * 1024)
        return FileResponse(
            path,
            media_type='application/octet-stream',
            headers=get_file_download_headers(filename.strip('/').rsplit('/', 1)[-1]),
        )

    return StreamingResponse(
        stream_bytes(repo.get_zipped_objects()),
        media_type='application/zip',
        headers=get_file_download_headers(f'{node.uuid}.zip'),
    )


@read_router.get(
    '/{identifier}/download',
    response_class=FileResponse,
    responses={
        404: {'model': errors.NonExistentError, 'description': 'Resource Not Found'},
        409: {'model': errors.MultipleObjectsError, 'description': 'Multiple Resources Found'},
        422: {'model': errors.RequestValidationError | errors.InvalidInputError, 'description': 'Validation Error'},
        451: {'model': errors.InvalidLicenseError, 'description': 'Invalid License'},
    },
)
@with_dbenv()
def download_node(
    identifier: EntityIdentifier,
    directory: t.Annotated[Path, Depends(download_directory, scope='request')],
    format: t.Annotated[
        str | None,
        Query(description='Data export format, or archive for an AiiDA provenance archive of any node'),
    ] = None,
    options: t.Annotated[
        str | None,
        Query(description='Additional options for archive downloads, provided as a JSON string'),
    ] = None,
) -> FileResponse:
    """Download an AiiDA node by UUID or PK.

    Data export formats are listed by /nodes/download-formats. All nodes support
    ``archive``. Archive traversal options can be supplied as a JSON object via
    ``options``. Raw process ZIPs are available at /processes/{identifier}/dump.
    Downloads do not modify AiiDA nodes and work in read-only mode.
    """

    if format is None:
        raise restapi_exceptions.InvalidRequestError(
            'Please specify the download format. '
            'The available download formats can be '
            'queried using the /nodes/download-formats endpoint.'
        )

    options_dict: dict[str, t.Any] = {}
    if format == 'archive' and options:
        try:
            options_dict = json.loads(options)
        except json.JSONDecodeError as exc:
            raise restapi_exceptions.InvalidRequestError(f"Invalid JSON in 'options': {exc.msg}") from exc
        if not isinstance(options_dict, dict) or {'entities', 'filename'} & options_dict.keys():
            raise restapi_exceptions.InvalidRequestError(
                "Archive 'options' must be a JSON object without 'entities' or 'filename'."
            )

    path = service.export_download(identifier, format, directory, options_dict)
    return FileResponse(
        path,
        media_type=f'application/{"zip" if format == "archive" else format}',
        headers=get_file_download_headers(path.name),
    )


@read_router.post(
    '/{identifier}/deletion-preview',
    response_class=JsonApiResponse,
    response_model=aiida.NodeDeletionPreviewDocument,
    response_model_exclude_none=True,
    responses={
        404: {'model': errors.NonExistentError, 'description': 'Node not found'},
        409: {'model': JsonApiErrorDocument, 'description': 'Cascade changed during preview'},
        422: {'model': JsonApiErrorDocument, 'description': 'Invalid traversal rules'},
    },
)
@with_dbenv()
def preview_node_deletion(
    identifier: EntityIdentifier,
    options: NodeDeletionPreview,
) -> dict[str, t.Any]:
    """Preview the complete node cascade for an AiiDA deletion."""
    node, nodes = service.preview_deletion(identifier, options.traversal_rules)
    return {'data': {'type': 'node-deletion-previews', 'id': node.uuid, 'attributes': {'nodes': nodes}}}


@write_router.post(
    '',
    response_class=JsonApiResponse,
    response_model=aiida.NodeResourceDocument,
    response_model_exclude_none=True,
    responses={
        403: {'model': errors.StoringNotAllowedError},
        422: {
            'model': t.Union[errors.RequestValidationError, errors.InvalidInputError, errors.InvalidNodeTypeError],
            'description': 'Validation Error | Invalid Input Error | Invalid Node Type',
        },
    },
)
@with_dbenv()
def create_node(
    request: Request,
    model: t.Annotated[NodeAttributesModelUnion, Body(discriminator='node_type')],
) -> dict[str, t.Any]:
    """Create a new AiiDA node from an attributes-based payload."""
    result = service.add(model)
    return JsonApi.resource(
        request,
        result,
        resource_identity=orm.Node.identity_field,
        resource_type='nodes',
    )


@write_router.post(
    '/constructor',
    response_class=JsonApiResponse,
    response_model=aiida.NodeResourceDocument,
    response_model_exclude_none=True,
    responses={
        403: {'model': errors.StoringNotAllowedError},
        422: {
            'model': t.Union[errors.RequestValidationError, errors.InvalidInputError, errors.InvalidNodeTypeError],
            'description': 'Validation Error | Invalid Input Error | Invalid Node Type',
        },
    },
)
@with_dbenv()
def create_node_constructor(
    request: Request,
    model: t.Annotated[NodeConstructorModelUnion, Body(discriminator='node_type')],
) -> dict[str, t.Any]:
    """Create a new AiiDA node from a constructor-based payload."""
    result = service.add(model)
    return JsonApi.resource(
        request,
        result,
        resource_identity=orm.Node.identity_field,
        resource_type='nodes',
    )


@write_router.post(
    '/file-upload',
    response_class=JsonApiResponse,
    response_model=aiida.NodeResourceDocument,
    response_model_exclude_none=True,
    responses={
        400: {'model': errors.JsonDecodingError, 'description': 'JSON Decoding Error'},
        403: {'model': errors.StoringNotAllowedError, 'description': 'Storing Not Allowed'},
        422: {
            'model': t.Union[errors.RequestValidationError, errors.InvalidInputError, errors.InvalidNodeTypeError],
            'description': 'Validation Error | Invalid Input Error | Invalid Node Type',
        },
    },
)
@with_dbenv()
def create_node_with_files(
    request: Request,
    params: t.Annotated[
        str,
        Form(
            description='JSON string correpsonding to the same payload as the POST /nodes endpoint for the '
            'given `node_type`'
        ),
    ],
    files: list[UploadFile],
) -> dict[str, t.Any]:
    """Create new AiiDA node with files."""
    payload = t.cast(dict, json.loads(params))

    if 'args' in payload:
        raise restapi_exceptions.InvalidRequestError("File upload endpoint does not support constructor 'args'.")

    node_type = payload.get('node_type')
    if not isinstance(node_type, str):
        raise restapi_exceptions.InvalidRequestError("The 'node_type' field is missing in the payload.")

    Model = t.cast(type[orm.Node.WriteModel], model_registry.get_model(node_type, 'write'))

    files_dict: dict[str, UploadFile] = {}
    for upload in files:
        if (target := upload.filename) in files_dict:
            raise restapi_exceptions.InvalidRequestError(f"Duplicate target path '{target}' in upload")
        files_dict[target] = upload

    if 'attributes' not in payload:
        payload['attributes'] = {}

    model = Model(**payload)

    result = service.add(model, files=files_dict)
    return JsonApi.resource(
        request,
        result,
        resource_identity=orm.Node.identity_field,
        resource_type='nodes',
    )


@write_router.patch(
    '/{identifier}',
    response_class=JsonApiResponse,
    response_model=aiida.NodeResourceDocument,
    response_model_exclude_none=True,
    responses={
        403: {'model': errors.StoringNotAllowedError},
        404: {'model': errors.NonExistentError},
        409: {'model': errors.MultipleObjectsError},
        422: {
            'model': t.Union[errors.RequestValidationError, errors.InvalidInputError, errors.InvalidNodeTypeError],
            'description': 'Validation Error | Invalid Input Error | Invalid Node Type',
        },
    },
)
@with_dbenv()
def update_node(
    request: Request,
    identifier: EntityIdentifier,
    model: orm.Node.MutableNodeFields,
) -> dict[str, t.Any]:
    """Update the mutable fields of an existing AiiDA node.

    Updatable fields: 'label', 'description', 'extras'
    """
    result = service.update(identifier, model)
    return JsonApi.resource(
        request,
        result,
        resource_identity=orm.Node.identity_field,
        resource_type='nodes',
    )


@write_router.delete(
    '/{identifier}',
    status_code=204,
    response_class=Response,
    responses={
        404: {'model': errors.NonExistentError, 'description': 'Node not found'},
        409: {'model': JsonApiErrorDocument, 'description': 'Cascade differs from the confirmed preview'},
        422: {'model': JsonApiErrorDocument, 'description': 'Invalid deletion confirmation'},
    },
)
@with_dbenv()
def delete_node(identifier: EntityIdentifier, confirmation: NodeDeletionConfirmation) -> Response:
    """Delete the confirmed AiiDA node cascade."""
    service.delete(identifier, confirmation.traversal_rules, confirmation.confirmed_uuids)
    return Response(status_code=204)
