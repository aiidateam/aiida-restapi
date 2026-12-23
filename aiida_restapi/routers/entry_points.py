"""Read-only discovery of installed AiiDA calculation plugins."""

from aiida.plugins.entry_point import get_entry_point_names
from fastapi import APIRouter

from aiida_restapi.common.responses import JsonApiResponse
from aiida_restapi.jsonapi.models.aiida import CalculationEntryPointsDocument

metadata_router = APIRouter(prefix='/entry-points')


@metadata_router.get(
    '/calculations',
    response_class=JsonApiResponse,
    response_model=CalculationEntryPointsDocument,
    response_model_exclude_none=True,
)
async def get_calculation_entry_points() -> dict:
    """List installed aiida.calculations entry-point names without loading plugins."""
    names = sorted(set(get_entry_point_names('aiida.calculations')))
    return {'data': [{'type': 'calculation-entry-points', 'id': name, 'attributes': {'name': name}} for name in names]}
