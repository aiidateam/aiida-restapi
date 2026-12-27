"""Declaration of FastAPI router for AiiDA's QueryBuilder."""

from __future__ import annotations

import typing as t
from datetime import datetime

from aiida import orm
from aiida.cmdline.utils.decorators import with_dbenv
from fastapi import APIRouter, Query, Request

from aiida_restapi.common.exceptions import QueryBuilderException
from aiida_restapi.common.responses import JsonApiResponse
from aiida_restapi.common.session import StorageSessionRoute
from aiida_restapi.jsonapi.adapters import JsonApiAdapter as JsonApi
from aiida_restapi.jsonapi.models import errors
from aiida_restapi.jsonapi.models.base import JsonApiResourceDocument
from aiida_restapi.models.querybuilder import QueryBuilderDict

read_router = APIRouter(prefix='/querybuilder', route_class=StorageSessionRoute)

_DATETIME_FILTER_FIELDS = {'ctime', 'mtime', 'time'}


def _parse_datetime_filter_value(value: t.Any) -> t.Any:
    """Convert ISO-8601 datetime strings in a QueryBuilder filter expression."""
    if isinstance(value, str):
        try:
            return datetime.fromisoformat(value.replace('Z', '+00:00'))
        except ValueError as exception:
            raise ValueError(f'Invalid ISO-8601 datetime filter value: {value!r}.') from exception
    if isinstance(value, list):
        return [_parse_datetime_filter_value(item) for item in value]
    if isinstance(value, dict):
        return {key: _parse_datetime_filter_value(item) for key, item in value.items()}
    return value


def normalize_datetime_filters(filters: dict[str, dict[str, t.Any]] | None) -> dict[str, dict[str, t.Any]] | None:
    """Convert JSON datetime operands for AiiDA's datetime QueryBuilder fields."""
    if filters is None:
        return None

    normalized: dict[str, dict[str, t.Any]] = {}
    for tag, tag_filters in filters.items():
        normalized[tag] = {}
        for field, expression in tag_filters.items():
            field_name = field.rsplit('.', 1)[-1]
            normalized[tag][field] = (
                _parse_datetime_filter_value(expression) if field_name in _DATETIME_FILTER_FIELDS else expression
            )
    return normalized


@read_router.post(
    '',
    response_class=JsonApiResponse,
    response_model=JsonApiResourceDocument,
    response_model_exclude_none=True,
    responses={
        422: {
            'model': t.Union[errors.RequestValidationError, errors.QueryBuilderError],
            'description': 'Validation Error | Query Builder Error',
        },
    },
)
@with_dbenv()
def query_builder(
    request: Request,
    query: QueryBuilderDict,
    full: t.Annotated[
        bool,
        Query(description='Whether to return full results (minimal=False).'),
    ] = False,
) -> dict[str, t.Any]:
    """Execute a QueryBuilder query based on the provided dictionary."""
    query_dict = query.model_dump()

    limit = query_dict.pop('limit', 10) or 1
    offset = query_dict.get('offset', 0) or 0

    try:
        query_dict['filters'] = normalize_datetime_filters(query_dict.get('filters'))
        qb = orm.QueryBuilder.from_dict(query_dict)
        total = qb.count()
        qb.limit(limit)
        results = qb.dict()
    except Exception as exception:
        raise QueryBuilderException(str(exception)) from exception

    try:
        normalized_results = {
            'query_id': 'qb-result',
            'results': [normalize_result(result, minimal=not full) for result in results],
        }
    except Exception as exception:
        raise QueryBuilderException(str(exception)) from exception

    return JsonApi.resource(
        request,
        normalized_results,
        resource_identity='query_id',
        resource_type='qb-results',
        meta={
            'total': total,
            'page': (offset // limit) + 1,
            'page_size': limit,
        },
    )


ALIAS_MAP = {
    'id': 'pk',
    'dbcomputer_id': 'computer',
    'user_id': 'user',
    'dbnode_id': 'node',
}


def normalize_result(
    result: dict[str, dict[str, t.Any]],
    minimal: bool = True,
) -> dict[str, dict[str, t.Any]]:
    """Serialize any entities in the QueryBuilder result.

    If the result only contains a single projection of the entity, it will be serialized flat.
    Otherwise, the projections will be normalized, serializing any entities under the '*' key
    and mapping DB keys to their public aliases (e.g. 'id' -> 'pk').

    :param result: The QueryBuilder result.
    :type result: dict[str, dict[str, t.Any]]
    :param minimal: Whether to serialize entities in minimal form.
    :type minimal: bool
    :return: The parsed result.
    :rtype: dict[str, dict[str, t.Any]]
    """
    for tag, projections in result.items():
        if len(projections) == 1 and '*' in projections:
            result[tag] = projections['*'].serialize(minimal=minimal)
            continue

        normalized: dict[str, dict[str, t.Any]] = {}
        for key, projection in projections.items():
            if key == '*':
                normalized[key] = projection.serialize(minimal=minimal)
            else:
                normalized[ALIAS_MAP.get(key, key)] = projection
        result[tag] = normalized

    return result
