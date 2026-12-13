"""Test the /querybuilder endpoint"""

from datetime import datetime, timedelta

import pytest
from aiida import orm
from fastapi.testclient import TestClient

from aiida_restapi.routers.querybuilder import normalize_datetime_filters


def test_normalize_datetime_filters_recurses_through_querybuilder_expressions():
    filters = {
        'structures': {
            'ctime': {
                'and': [
                    {'>': '2026-11-01T00:00:00Z'},
                    {'<=': '2026-11-08T00:00:00+00:00'},
                ]
            },
            'pk': {'==': 42},
        }
    }

    normalized = normalize_datetime_filters(filters)

    assert normalized is not None
    bounds = normalized['structures']['ctime']['and']
    assert bounds[0]['>'].isoformat() == '2026-11-01T00:00:00+00:00'
    assert bounds[1]['<='].isoformat() == '2026-11-08T00:00:00+00:00'
    assert normalized['structures']['pk'] == {'==': 42}


@pytest.mark.usefixtures('default_nodes')
def test_querybuilder_all(client: TestClient):
    """Test a simple QueryBuilder request."""
    response = client.post(
        '/querybuilder',
        json={
            'path': [
                {
                    'entity_type': 'data.core.base.',
                    'orm_base': 'node',
                    'tag': 'nodes',
                },
            ],
            'project_map': {},
        },
    )
    assert response.status_code == 200, response.text
    assert len(response.json()['data']['attributes']['results']) == 4


def test_querybuilder_accepts_iso_datetime_filter(
    client: TestClient,
    default_nodes: list[str],
):
    """The JSON endpoint parses datetime strings before passing filters to AiiDA."""
    node = orm.load_node(default_nodes[0])
    start = (node.ctime - timedelta(seconds=1)).isoformat()
    end = (node.ctime + timedelta(seconds=1)).isoformat()
    response = client.post(
        '/querybuilder',
        json={
            'path': [
                {
                    'entity_type': 'data.core.base.',
                    'orm_base': 'node',
                    'tag': 'nodes',
                },
            ],
            'filters': {
                'nodes': {
                    'ctime': {'and': [{'>': start}, {'<=': end}]},
                },
            },
            'project': {'nodes': ['pk']},
            'project_map': {},
            'limit': 100,
            'offset': 0,
        },
    )

    assert response.status_code == 200, response.text
    pks = [result['nodes']['pk'] for result in response.json()['data']['attributes']['results']]
    assert node.pk in pks


@pytest.mark.usefixtures('default_nodes')
def test_querybuilder_full(client: TestClient):
    """Test QueryBuilder result with full response."""
    response = client.post(
        '/querybuilder?flat=true&full=true',
        json={
            'path': [
                {
                    'entity_type': 'data.core.int.Int.',
                    'orm_base': 'node',
                    'tag': 'integer',
                },
            ],
        },
    )
    assert response.status_code == 200, response.text
    result = response.json()['data']['attributes']['results'][0]['integer']
    assert 'attributes' in result
    assert 'value' in result['attributes']
    assert result['attributes']['value'] == 1
    assert 'extras' in result
    assert 'repository_metadata' in result


def test_querybuilder_node_in_group(client: TestClient, default_nodes: list[str], default_groups: list[str]):
    """Test a QueryBuilder request filtering integers by group membership."""
    node = orm.load_node(default_nodes[0])
    group = orm.load_group(default_groups[0])
    group.add_nodes(node)
    response = client.post(
        '/querybuilder?flat=true',
        json={
            'path': [
                {
                    'entity_type': 'group.core.',
                    'orm_base': 'group',
                    'tag': 'group',
                },
                {
                    'entity_type': 'data.core.int.Int.',
                    'orm_base': 'node',
                    'joining_keyword': 'with_group',
                    'joining_value': 'group',
                    'tag': 'node',
                },
            ],
            'filters': {
                'group': {
                    'pk': group.pk,
                }
            },
            'project': {
                'group': [
                    'label',
                ],
                'node': [
                    'pk',
                    'attributes.value',
                ],
            },
        },
    )
    assert response.status_code == 200, response.text
    result = response.json()['data']['attributes']['results']
    assert result == [
        {
            'group': {
                'label': group.label,
            },
            'node': {
                'pk': node.pk,
                'attributes.value': node.value,
            },
        }
    ]


def _format_time(time: datetime) -> str:
    """Format a time string to ISO 8601 format with 'Z' suffix for UTC."""
    return time.isoformat().replace('+00:00', 'Z')


def test_querybuilder_result_normalization(client: TestClient, default_nodes: list[str], default_groups: list[str]):
    """Test the normalization of QueryBuilder results."""
    node = orm.load_node(default_nodes[0])
    group = orm.load_group(default_groups[0])
    group.add_nodes(node)
    response = client.post(
        '/querybuilder?flat=true',
        json={
            'path': [
                {
                    'entity_type': 'group.core.',
                    'orm_base': 'group',
                    'tag': 'group',
                },
                {
                    'entity_type': 'data.core.int.Int.',
                    'orm_base': 'node',
                    'joining_keyword': 'with_group',
                    'joining_value': 'group',
                    'tag': 'node',
                },
            ],
            'filters': {
                'group': {
                    'pk': group.pk,
                }
            },
            'project': {
                'group': [
                    '*',
                ],
                'node': [
                    '*',
                ],
            },
        },
    )
    assert response.status_code == 200, response.text
    result = response.json()['data']['attributes']['results']
    assert result == [
        {
            'group': {
                'pk': group.pk,
                'uuid': str(group.uuid),
                'type_string': group.type_string,
                'label': group.label,
                'description': group.description,
                'time': _format_time(group.time),
                'user': group.user.id,
            },
            'node': {
                'pk': node.pk,
                'uuid': str(node.uuid),
                'node_type': node.node_type,
                'label': node.label,
                'description': node.description,
                'ctime': _format_time(node.ctime),
                'mtime': _format_time(node.mtime),
                'user': node.user.id,
            },
        }
    ]
