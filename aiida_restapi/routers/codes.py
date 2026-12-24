"""Code-specific AiiDA resource operations."""

import typing as t
from pathlib import Path

from aiida import orm
from aiida.cmdline.utils.decorators import with_dbenv
from fastapi import APIRouter, Depends, Request, Response
from fastapi.responses import FileResponse

from aiida_restapi.common.exceptions import InvalidRequestError
from aiida_restapi.common.responses import JsonApiResponse, download_directory, get_file_download_headers
from aiida_restapi.common.types import EntityIdentifier
from aiida_restapi.jsonapi.adapters import JsonApiAdapter as JsonApi
from aiida_restapi.jsonapi.models import errors
from aiida_restapi.jsonapi.models.aiida import InstalledCodeTestDocument, NodeResourceDocument
from aiida_restapi.jsonapi.models.base import JsonApiErrorDocument
from aiida_restapi.models.code import DuplicateCodeFields
from aiida_restapi.services import code as code_service
from aiida_restapi.services import diagnostics
from aiida_restapi.services.computer import ComputerService
from aiida_restapi.services.node import NodeService

read_router = APIRouter(prefix='/codes')
write_router = APIRouter(prefix='/codes')

service = NodeService()
computer_service = ComputerService()


@read_router.get(
    '/{identifier}/export',
    response_class=FileResponse,
    responses={
        200: {
            'description': 'CLI setup YAML, or ZIP containing YAML and portable files',
            'content': {'application/yaml': {}, 'application/zip': {}},
        },
        404: {'model': errors.NonExistentError, 'description': 'Code not found'},
        422: {'model': errors.RequestValidationError, 'description': 'The node is not a Code'},
    },
)
@with_dbenv()
def export_code(
    identifier: EntityIdentifier,
    directory: t.Annotated[Path, Depends(download_directory, scope='request')],
) -> FileResponse:
    """Download Code setup and portable files for CLI use."""
    code = code_service.load_code(identifier)
    path = code_service.export_code(code, directory)
    media_type = 'application/zip' if path.suffix == '.zip' else 'application/yaml'
    return FileResponse(path, media_type=media_type, headers=get_file_download_headers(path.name))


@write_router.post(
    '/{identifier}/test',
    response_class=JsonApiResponse,
    response_model=InstalledCodeTestDocument,
    response_model_exclude_none=True,
    responses={
        404: {'model': errors.NonExistentError, 'description': 'Node or Computer configuration not found'},
        422: {'model': errors.RequestValidationError, 'description': 'Unsupported Code or Computer configuration'},
        503: {'description': 'Diagnostic capacity exhausted'},
    },
)
@with_dbenv()
async def test_installed_code(request: Request, identifier: EntityIdentifier) -> dict[str, t.Any]:
    """Test whether an InstalledCode's absolute executable path is executable without running it."""
    code = service.load_one(identifier)
    if not isinstance(code, orm.InstalledCode):
        raise InvalidRequestError('Only InstalledCodes can be tested.')
    computer_service.validate_computer_for_testing(code.computer)
    attributes = await diagnostics.run_diagnostics(request.app.state.profile_name, code.uuid, 'code')
    return {'data': {'type': 'installed-code-test', 'id': code.uuid, 'attributes': attributes}}


@write_router.post(
    '/{identifier}/duplicate',
    response_class=JsonApiResponse,
    response_model=NodeResourceDocument,
    response_model_exclude_none=True,
    responses={
        404: {'model': errors.NonExistentError, 'description': 'Code or Computer not found'},
        409: {'model': JsonApiErrorDocument, 'description': 'Code label already exists'},
        422: {'model': errors.RequestValidationError, 'description': 'Invalid Code or override'},
    },
)
@with_dbenv()
def duplicate_code(request: Request, identifier: EntityIdentifier, fields: DuplicateCodeFields) -> dict[str, t.Any]:
    """Duplicate a Code with optional setup overrides."""
    duplicate = code_service.duplicate_code(code_service.load_code(identifier), fields)
    return JsonApi.resource(
        request,
        duplicate.serialize(minimal=True),
        resource_identity=orm.Node.identity_field,
        resource_type='nodes',
    )


@write_router.post(
    '/{identifier}/hide',
    status_code=204,
    response_class=Response,
    responses={404: {'model': errors.NonExistentError}, 422: {'model': errors.RequestValidationError}},
)
@with_dbenv()
def hide_code(identifier: EntityIdentifier) -> Response:
    """Hide a Code from the default CLI listing."""
    code_service.set_hidden(code_service.load_code(identifier), True)
    return Response(status_code=204)


@write_router.post(
    '/{identifier}/reveal',
    status_code=204,
    response_class=Response,
    responses={404: {'model': errors.NonExistentError}, 422: {'model': errors.RequestValidationError}},
)
@with_dbenv()
def reveal_code(identifier: EntityIdentifier) -> Response:
    """Reveal a Code in the default CLI listing."""
    code_service.set_hidden(code_service.load_code(identifier), False)
    return Response(status_code=204)
