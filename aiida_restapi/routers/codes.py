"""Code-specific AiiDA resource operations."""

import typing as t

from aiida import orm
from aiida.cmdline.utils.decorators import with_dbenv
from fastapi import APIRouter, Request

from aiida_restapi.common.exceptions import InvalidRequestError
from aiida_restapi.common.responses import JsonApiResponse
from aiida_restapi.common.types import EntityIdentifier
from aiida_restapi.jsonapi.models import errors
from aiida_restapi.jsonapi.models.aiida import InstalledCodeTestDocument
from aiida_restapi.services import diagnostics
from aiida_restapi.services.computer import ComputerService
from aiida_restapi.services.node import NodeService

write_router = APIRouter(prefix='/codes')

service = NodeService[orm.Node, orm.Node.ReadModel](orm.Node)
computer_service = ComputerService()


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
