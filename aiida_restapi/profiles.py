"""Profile request scope validation."""

from uuid import UUID

from aiida.manage.configuration import get_profile
from fastapi import Request

from aiida_restapi.common.exceptions import ProfileUnavailable


def require_profile(request: Request, profile_uuid: UUID) -> None:
    """Reject requests for an unavailable profile before executing a route."""
    active = get_profile()
    profile_id = request.app.state.profile_uuid
    if active is None or UUID(active.uuid) != profile_id or profile_uuid != profile_id:
        raise ProfileUnavailable('The requested profile is not available from this API.')


def profile_api_path(request: Request) -> str:
    """Return the external API prefix including the current profile scope."""
    profile_uuid = request.path_params['profile_uuid']
    return f'{request.app.state.api_path}/profiles/{profile_uuid}'
