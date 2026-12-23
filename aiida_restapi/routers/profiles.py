"""Profile discovery endpoints."""

from fastapi import APIRouter, Request

from aiida_restapi.common.responses import JsonApiResponse
from aiida_restapi.jsonapi.models.aiida import ProfileResource
from aiida_restapi.jsonapi.models.base import JsonApiCollectionDocument

read_router = APIRouter(prefix='/profiles')


@read_router.get(
    '',
    response_class=JsonApiResponse,
    response_model=JsonApiCollectionDocument[ProfileResource],
    response_model_exclude_none=True,
)
async def list_profiles(request: Request) -> dict:
    """List profiles available through this API."""
    return {
        'links': {'self': str(request.url)},
        'data': [
            {
                'type': 'profiles',
                'id': request.app.state.profile_uuid.hex,
                'attributes': {'name': request.app.state.profile_name},
            }
        ],
    }
