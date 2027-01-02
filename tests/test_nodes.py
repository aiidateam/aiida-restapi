"""Test the /nodes endpoint"""

from __future__ import annotations

import asyncio
import io
import json
import typing as t
from pathlib import Path
from zipfile import ZipFile

import pytest
from aiida import orm
from aiida.common.links import LinkType
from aiida.engine import ProcessState
from aiida.manage import get_manager
from aiida.tools.archive.abstract import get_format
from fastapi.testclient import TestClient
from httpx import AsyncClient

if t.TYPE_CHECKING:
    from pydantic import BaseModel


def test_get_node_schema(client: TestClient):
    """Test get schema for nodes."""
    response = client.get('/v0/nodes/schema')
    assert response.status_code == 200
    result = response.json()
    assert 'properties' in result
    assert sorted(result['properties'].keys()) == sorted(orm.Node.fields.keys())
    assert 'attributes' in result['properties']
    attributes = result['properties']['attributes']
    assert '$ref' in attributes
    assert attributes['$ref'].endswith('AttributesModel')
    assert '$defs' in result
    assert 'AttributesModel' in result['$defs']
    assert not result['$defs']['AttributesModel']['properties']


@pytest.mark.parametrize(
    'which, model, name',
    [
        ['read', orm.Int.ReadModel, 'AttributesModel'],
        ['write', orm.Int.WriteModel, 'AttributesWriteModel'],
    ],
)
def test_get_node_schema_by_type(client: TestClient, which: str, model: type[BaseModel], name: str):
    """Test get schema for nodes by valid type."""
    response = client.get(f'/v0/nodes/schema?type=data.core.int.Int.&which={which}')
    assert response.status_code == 200
    result = response.json()
    assert 'properties' in result
    assert sorted(result['properties'].keys()) == sorted(model.model_fields.keys())
    assert 'attributes' in result['properties']
    attributes = result['properties']['attributes']
    assert '$ref' in attributes
    assert attributes['$ref'].endswith(name)
    assert '$defs' in result
    assert name in result['$defs']
    assert result['$defs'][name]['title'] == f'Int{name}'
    assert result['$defs'][name]['properties']
    fields = orm.Int.fields.keys()
    assert all(f'attributes.{key}' in fields for key in result['$defs'][name]['properties'].keys())


def test_get_node_schema_by_invalid_type(client: TestClient):
    """Test get schema for nodes with invalid type."""
    response = client.get('/v0/nodes/schema?type=this_is_not_a_valid_type')
    assert response.status_code == 422


def test_get_node_projections(client: TestClient):
    """Test get projections for nodes."""
    response = client.get('/v0/nodes/projections')
    assert response.status_code == 200
    assert response.json() == sorted(orm.Node.fields.keys())


def test_delete_node_requires_matching_cascade(client: TestClient):
    """Deletion must reject a stale preview and remove only the confirmed cascade."""
    source = orm.Int(1).store()
    calculation = orm.CalcFunctionNode()
    calculation.base.links.add_incoming(source, link_type=LinkType.INPUT_CALC, link_label='input')
    calculation.store()
    output = orm.Int(2)
    output.base.links.add_incoming(calculation, link_type=LinkType.CREATE, link_label='output')
    output.store()

    url = f'/nodes/{source.uuid}'
    preview = client.post(f'{url}/deletion-preview', json={})
    assert preview.status_code == 200
    entries = preview.json()['data']['attributes']['nodes']
    assert {entry['uuid'] for entry in entries} == {source.uuid, calculation.uuid, output.uuid}

    confirmation = {'confirmed_uuids': [entry['uuid'] for entry in entries]}
    dependent = orm.CalcFunctionNode()
    dependent.base.links.add_incoming(output, link_type=LinkType.INPUT_CALC, link_label='input')
    dependent.store()
    response = client.request('DELETE', url, json=confirmation)
    assert response.status_code == 409
    assert orm.load_node(source.uuid)
    assert orm.load_node(calculation.uuid)
    assert orm.load_node(output.uuid)
    assert orm.load_node(dependent.uuid)

    preview = client.post(f'{url}/deletion-preview', json={})
    assert preview.status_code == 200
    confirmation['confirmed_uuids'] = [entry['uuid'] for entry in preview.json()['data']['attributes']['nodes']]
    response = client.request('DELETE', url, json=confirmation)
    assert response.status_code == 204
    assert orm.QueryBuilder().append(orm.Node).count() == 0


def test_node_deletion_options_and_read_only(client: TestClient, read_only_app):
    """Preview supports toggleable rules and remains available in read-only mode."""
    calculation = orm.CalcFunctionNode().store()
    output = orm.Int(1)
    output.base.links.add_incoming(calculation, link_type=LinkType.CREATE, link_label='output')
    output.store()
    url = f'/nodes/{calculation.uuid}'
    options = {'traversal_rules': {'create_forward': False}}
    with TestClient(read_only_app) as readonly:
        preview = readonly.post(f'{url}/deletion-preview', json=options)
        assert preview.status_code == 200
        assert [node['uuid'] for node in preview.json()['data']['attributes']['nodes']] == [calculation.uuid]
        response = readonly.request('DELETE', url, json={'confirmed_uuids': [calculation.uuid], **options})
        assert response.status_code in (404, 405)

    assert (
        client.post(f'{url}/deletion-preview', json={'traversal_rules': {'input_calc_forward': False}}).status_code
        == 422
    )
    assert (
        client.post(f'{url}/deletion-preview', json={'traversal_rules': {'create_forward': 'false'}}).status_code == 422
    )
    assert client.request('DELETE', url, json={'confirmed_uuids': []}).status_code == 422
    assert client.post('/nodes/999999999/deletion-preview', json={}).status_code == 404

    response = client.request('DELETE', url, json={'confirmed_uuids': [calculation.uuid], **options})
    assert response.status_code == 204
    assert orm.load_node(output.uuid)


def test_get_node_projections_by_type(client: TestClient):
    """Test get projections for nodes by valid type."""
    response = client.get('/v0/nodes/projections?type=data.core.int.Int.')
    assert response.status_code == 200
    result = response.json()
    assert result == sorted(orm.Int.fields.keys())
    assert 'attributes.source' in result
    assert 'attributes.value' in result


def test_get_node_projections_by_invalid_type(client: TestClient):
    """Test get projections for nodes with invalid type."""
    response = client.get('/v0/nodes/projections?type=this_is_not_a_valid_type')
    assert response.status_code == 422


def test_get_nodes_statistics(client: TestClient):
    """Test get statistics for nodes."""
    from aiida_restapi.models.node import NodeStatistics

    response = client.get('/nodes/statistics')
    assert response.status_code == 200
    result = response.json()
    assert NodeStatistics.model_validate(result)


def test_get_download_formats(client: TestClient):
    """Test get download formats for nodes."""
    response = client.get('/v0/nodes/download-formats')
    assert response.status_code == 200
    reference = {
        'data.core.array.ArrayData.|': ['json'],
        'data.core.array.bands.BandsData.|': [
            'agr',
            'agr_batch',
            'dat_blocks',
            'dat_multicolumn',
            'gnuplot',
            'json',
            'mpl_pdf',
            'mpl_png',
            'mpl_singlefile',
            'mpl_withjson',
        ],
        'data.core.array.kpoints.KpointsData.|': ['json'],
        'data.core.array.projection.ProjectionData.|': ['json'],
        'data.core.array.trajectory.TrajectoryData.|': ['cif', 'json', 'xsf'],
        'data.core.array.xy.XyData.|': ['json'],
        'data.core.cif.CifData.|': ['cif'],
        'data.core.structure.StructureData.|': ['chemdoodle', 'cif', 'xsf', 'xyz'],
        'data.core.upf.UpfData.|': ['json', 'upf'],
    }
    result = response.json()
    for key, value in reference.items():
        if key not in result:
            raise AssertionError(f'The key {key!r} is not found in the response: {result}')
        if not set(value) <= set(result[key]):
            raise AssertionError(f'The value {value} in key {key!r} is not contained in the response: {result}')


@pytest.mark.anyio
@pytest.mark.parametrize('exclude_parents', [False, True])
async def test_download_archive_preserves_traversal_options(
    async_client: AsyncClient, exclude_parents: bool, download_directory: Path
):
    """Archives include descendants and optionally omit creators of workflow inputs."""
    creator = orm.CalcFunctionNode().store()
    value = orm.Int(1)
    value.base.links.add_incoming(creator, link_type=LinkType.CREATE, link_label='result')
    value.store()
    workflow = orm.WorkChainNode()
    workflow.base.links.add_incoming(value, link_type=LinkType.INPUT_WORK, link_label='value')
    workflow.store()
    child = orm.WorkChainNode()
    child.base.links.add_incoming(workflow, link_type=LinkType.CALL_WORK, link_label='relax')
    child.store()
    for process in (creator, child, workflow):
        process.set_process_state(ProcessState.FINISHED)
        process.set_exit_status(0)
        process.seal()
    params = {'format': 'archive'}
    if exclude_parents:
        params['options'] = json.dumps(
            {'call_calc_backward': False, 'call_work_backward': False, 'create_backward': False}
        )

    response = await async_client.get(f'/nodes/{workflow.uuid}/download', params=params)

    assert response.status_code == 200
    assert response.headers['content-type'] == 'application/zip'
    assert f'{workflow.uuid}.aiida' in response.headers['content-disposition']
    assert list(download_directory.iterdir()) == []
    archive_path = download_directory / 'download.aiida'
    archive_path.write_bytes(response.content)
    with get_format().open(archive_path, mode='r') as reader:
        uuids = set(reader.querybuilder().append(orm.Node, project='uuid').all(flat=True))
    expected = {value.uuid, workflow.uuid, child.uuid}
    if not exclude_parents:
        expected.add(creator.uuid)
    assert uuids == expected


@pytest.mark.anyio
@pytest.mark.parametrize('options', ['[', '[]', 'null', '{"filename": "/tmp/export.aiida"}'])
async def test_download_archive_rejects_invalid_options(
    async_client: AsyncClient, options: str, download_directory: Path
):
    node = orm.Int(1).store()
    response = await async_client.get(f'/nodes/{node.uuid}/download', params={'format': 'archive', 'options': options})
    assert response.status_code == 422
    assert response.json()['errors'][0]['title'] == 'InvalidRequestError'
    assert list(download_directory.iterdir()) == []


def test_archive_download_available_in_read_only_mode(read_only_app):
    node = orm.WorkChainNode().store()
    node.set_process_state(ProcessState.KILLED)
    node.seal()
    with TestClient(read_only_app) as client:
        response = client.get(f'/nodes/{node.uuid}/download', params={'format': 'archive'})
    assert response.status_code == 200
    assert response.headers['content-type'] == 'application/zip'
    with ZipFile(io.BytesIO(response.content)) as archive:
        assert archive.namelist()


@pytest.mark.anyio
async def test_node_download_does_not_expose_raw_process_dump(async_client: AsyncClient) -> None:
    node = orm.WorkChainNode().store()
    node.set_process_state(ProcessState.FINISHED)
    node.seal()
    response = await async_client.get(f'/nodes/{node.uuid}/download', params={'format': 'raw'})
    assert response.status_code == 422
    assert 'format raw is not supported' in response.json()['errors'][0]['detail']


@pytest.mark.usefixtures('default_nodes')
def test_get_nodes(client: TestClient):
    """Test listing existing nodes."""
    response = client.get('/nodes')
    assert response.status_code == 200
    assert len(response.json()['data']) == 4


@pytest.mark.usefixtures('default_nodes')
def test_get_nodes_by_type(client: TestClient):
    """Test listing existing nodes by type."""
    response = client.get(
        '/nodes',
        params={'filter[node_type][in]': '["data.core.int.Int.", "data.core.float.Float."]'},
    )
    assert response.status_code == 200
    data = response.json()['data']
    assert len(data) == 2
    assert data[0]['attributes']['node_type'] == 'data.core.float.Float.'
    assert data[1]['attributes']['node_type'] == 'data.core.int.Int.'


@pytest.mark.usefixtures('default_nodes')
def test_get_nodes_with_filters(client: TestClient):
    """Test listing existing nodes with filters."""
    response = client.get('/nodes', params={'filter[attributes.value]': '1.1'})
    assert response.status_code == 200
    data = response.json()['data']
    assert len(data) == 1
    assert data[0]['attributes']['node_type'] == 'data.core.float.Float.'

    # Attributes are excluded, so we need to check separately by id
    check = client.get(f'/nodes/{data[0]["id"]}/attributes')
    assert check.status_code == 200
    assert check.json()['data']['attributes']['value'] == 1.1


@pytest.mark.usefixtures('default_nodes')
def test_get_nodes_in_order(client: TestClient):
    """Test listing existing nodes in order."""
    response = client.get('/nodes?sort=-ctime')
    assert response.status_code == 200
    data = response.json()['data']
    assert len(data) == 4
    ctimes = [result['attributes']['ctime'] for result in data]
    assert ctimes == sorted(ctimes, reverse=True)


@pytest.mark.usefixtures('default_nodes')
def test_get_nodes_pagination(client: TestClient):
    """Test listing existing nodes with pagination."""
    response = client.get('/nodes?page[limit]=2&page[offset]=0')
    assert response.status_code == 200
    document = response.json()
    data = document['data']
    assert len(data) == 2
    assert all(result['attributes']['pk'] in (1, 2) for result in data)
    assert document['meta'] == {'total': 4, 'offset': 0, 'limit': 2}
    assert 'page[offset]=2&page[limit]=2' in document['links']['next']

    check = client.get('/nodes?page[limit]=2&page[offset]=2')
    assert check.status_code == 200
    document = check.json()
    data = document['data']
    assert len(data) == 2
    assert all(result['attributes']['pk'] in (3, 4) for result in data)
    assert document['meta'] == {'total': 4, 'offset': 2, 'limit': 2}
    assert 'next' not in document['links']


def test_get_nodes_rejects_invalid_filter(client: TestClient):
    """Test malformed filter parameters return a JSON:API error document."""
    response = client.get('/nodes', params={'filter[label][unknown]': 'value'})
    assert response.status_code == 422
    assert response.json()['errors'][0]['status'] == '422'


def test_get_node_types(client: TestClient):
    """Test retrieving the available node types."""
    from aiida.plugins import get_entry_points

    from aiida_restapi.models.node import NodeType

    response = client.get('/v0/nodes/types')
    assert response.status_code == 200
    result = response.json()
    entry_points = get_entry_points('aiida.data') + get_entry_points('aiida.node')
    assert len(result) == len(entry_points) - 1  # `data` entrypoint is excluded
    first = result[0]
    assert NodeType.model_validate(first)
    assert set(first) == {'label', 'node_type', 'projections', 'node_schema'}
    assert client.get(first['projections']).status_code == 200
    assert client.get(first['node_schema']).status_code == 200


def test_get_node(client: TestClient, default_nodes: list[str | None]):
    """Test retrieving a single nodes."""
    node_id = default_nodes[0]
    response = client.get(f'/nodes/{node_id}')
    assert response.status_code == 200, response.content
    node = response.json()['data']
    attributes = node['attributes']
    assert 'user' not in attributes  # relationship
    assert set(attributes.keys()) == {
        'pk',
        'node_type',
        'uuid',
        'label',
        'description',
        'ctime',
        'mtime',
    }
    assert set(node['relationships'].keys()) == {
        'collection',
        'user',
        'groups',
        'comments',
        'attributes',
        'extras',
        'incoming',
        'outgoing',
        'repository_metadata',
    }


def test_get_node_by_pk(client: TestClient):
    """Test retrieving a node by PK."""
    node = orm.Int(value=11).store()
    response = client.get(f'/nodes/{node.pk}')
    assert response.status_code == 200
    assert response.json()['data']['id'] == node.uuid


def test_get_node_invalid_identifier(client: TestClient):
    """Test invalid identifier format returns 422."""
    response = client.get('/nodes/not-a-uuid-or-int')
    assert response.status_code == 422


def test_get_node_user(client: TestClient):
    """Test retrieving the user of a single node."""
    node = orm.Int(value=5).store()
    response = client.get(f'/nodes/{node.uuid}/user')
    assert response.status_code == 200
    assert response.json()['data']['attributes']['email'] == node.user.email


def test_get_node_computer(client: TestClient, default_computers: list[str]):
    """Test retrieving the computer of a single node."""
    computer = orm.load_computer(default_computers[0])
    node = orm.Int(value=5, computer=computer).store()
    response = client.get(f'/nodes/{node.uuid}/computer')
    assert response.status_code == 200
    assert response.json()['data']['attributes']['uuid'] == node.computer.uuid


def test_get_node_no_computer(client: TestClient):
    """Test retrieving the computer of a node with null computer raises an exception."""
    node = orm.Int(value=5).store()
    response = client.get(f'/nodes/{node.uuid}/computer')
    assert response.status_code == 404
    assert response.json()['errors'][0]['detail'] == f'Computer related to Node<{node.uuid}> not found.'


def test_get_node_groups(client: TestClient, default_groups: list[str]):
    """Test retrieving groups of a single node."""
    node = orm.Int(value=10).store()
    for group_id in default_groups:
        group = orm.load_group(group_id)
        group.add_nodes([node])
    response = client.get(f'/nodes/{node.uuid}/groups')
    assert response.status_code == 200
    data = response.json()['data']
    returned_group_ids = {item['id'] for item in data}
    assert returned_group_ids == set(default_groups)


def test_get_node_attributes(client: TestClient, default_nodes: list[str | None]):
    """Test retrieving attributes of a single node."""
    for node_id in default_nodes:
        response = client.get(f'/nodes/{node_id}/attributes')
        assert response.status_code == 200
        data = response.json()['data']
        node = orm.load_node(node_id)
        for key, value in node.base.attributes.items():
            assert key in data['attributes']
            assert data['attributes'][key] == value


def test_get_node_extras(client: TestClient, default_nodes: list[str | None]):
    """Test retrieving extras of a single node."""
    for node_id in default_nodes:
        response = client.get(f'/nodes/{node_id}/extras')
        assert response.status_code == 200
        data = response.json()['data']
        node = orm.load_node(node_id)
        for key, value in node.base.extras.items():
            assert key in data['attributes']
            assert data['attributes'][key] == value


def test_get_node_links(client: TestClient, mock_arithmetic_add: str):
    """Test retrieving links of a single node."""

    calc = orm.load_node(mock_arithmetic_add)

    response = client.get(f'/nodes/{calc.uuid}/links?direction=incoming')
    assert response.status_code == 200
    assert len(response.json()['data']) == 2  # x and y

    response = client.get(f'/nodes/{calc.uuid}/links?direction=outgoing')
    assert response.status_code == 200
    assert len(response.json()['data']) == 1  # sum


def test_get_node_repository_metadata(client: TestClient, array_data_node: orm.ArrayData):
    """Test retrieving repository metadata for a node."""
    response = client.get(f'/nodes/{array_data_node.uuid}/repo/metadata')
    assert response.status_code == 200
    metadata = response.json()['data']['attributes']
    default = orm.ArrayData.default_array_name + '.npy'
    assert default in metadata
    assert all(t in metadata[default] for t in ('type', 'binary', 'size', 'download'))
    assert metadata[default]['type'] == 'FILE'
    assert metadata[default]['binary'] is True
    assert 'zipped' in metadata
    assert all(t in metadata['zipped'] for t in ('type', 'binary', 'size', 'download'))
    assert metadata['zipped']['type'] == 'FILE'
    assert metadata['zipped']['binary'] is True


def test_get_node_file_contents(client: TestClient, array_data_node: orm.ArrayData):
    """Test retrieving file contents for a node."""
    import numpy as np

    default = orm.ArrayData.default_array_name
    response = client.get(f'/nodes/{array_data_node.uuid}/repo/contents?filename={default}.npy')
    assert response.status_code == 200
    assert isinstance(response.content, bytes)
    array = np.load(io.BytesIO(response.content))
    assert np.array_equal(array, array_data_node.get_array(default))


def test_repository_file_download_uses_bounded_reads_and_cleans_up(
    client: TestClient, download_directory: Path, monkeypatch: pytest.MonkeyPatch
):
    """Large repository files do not require an in-memory copy in the API."""
    from aiida.orm.nodes.repository import NodeRepository

    content = b'123456789\n' * 100_000
    node = orm.Data()
    node.base.repository.put_object_from_filelike(io.BytesIO(content), 'nested/test.dat')
    node.store()

    def reject_full_read(*args, **kwargs):
        raise AssertionError('The complete repository file was loaded into memory.')

    monkeypatch.setattr(NodeRepository, 'get_object_content', reject_full_read)
    response = client.get(f'/nodes/{node.uuid}/repo/contents', params={'filename': 'nested/test.dat'})
    assert response.status_code == 200
    assert response.headers['content-type'] == 'application/octet-stream'
    assert 'test.dat' in response.headers['content-disposition']
    assert response.content == content
    assert list(download_directory.iterdir()) == []


def test_repository_file_download_cleans_up_failed_copy(
    client: TestClient, download_directory: Path, monkeypatch: pytest.MonkeyPatch
):
    """Interrupted staging does not leave a partial copy on disk."""
    node = orm.Data()
    node.base.repository.put_object_from_filelike(io.BytesIO(b'contents'), 'file.txt')
    node.store()

    def fail_copy(source, target, length):
        target.write(source.read(2))
        raise OSError('Temporary storage is full')

    monkeypatch.setattr('aiida_restapi.routers.nodes.shutil.copyfileobj', fail_copy)
    with pytest.raises(OSError, match='Temporary storage is full'):
        client.get(f'/nodes/{node.uuid}/repo/contents', params={'filename': 'file.txt'})
    assert list(download_directory.iterdir()) == []


def test_repository_archive_download(client: TestClient):
    """Repository archives preserve all file contents."""
    node = orm.Data()
    node.base.repository.put_object_from_filelike(io.BytesIO(b'first\nsecond'), 'nested/file.txt')
    node.store()
    response = client.get(f'/nodes/{node.uuid}/repo/contents')
    assert response.status_code == 200
    assert response.headers['content-type'] == 'application/zip'
    with ZipFile(io.BytesIO(response.content)) as archive:
        assert archive.read('nested/file.txt') == b'first\nsecond'


@pytest.mark.anyio
async def test_concurrent_node_creation_uses_session_local_user(async_client: AsyncClient):
    """Concurrent requests must not attach the cached default user to multiple sessions."""
    session = get_manager().get_profile_storage().get_session()
    pool = session.get_bind().pool
    session.close()
    responses = await asyncio.gather(
        *(
            async_client.post(
                '/nodes',
                json={'node_type': 'data.core.int.Int.', 'attributes': {'value': value}},
            )
            for value in range(8)
        )
    )
    assert [response.status_code for response in responses] == [200] * 8
    assert len({response.json()['data']['id'] for response in responses}) == 8
    assert pool.checkedout() == 0


def test_create_dict(client: TestClient):
    """Test creating a new dict."""
    response = client.post(
        '/nodes',
        json={
            'node_type': 'data.core.dict.Dict.',
            'label': 'test_dict',
            'attributes': {'x': 1, 'y': 2},
        },
    )
    assert response.status_code == 200, response.content


def test_create_dict_constructor_args(client: TestClient):
    """Test creating a new dict using constructor args payload discrimination."""
    response = client.post(
        '/nodes/constructor',
        json={
            'node_type': 'data.core.dict.Dict.',
            'label': 'test_dict_constructor',
            'args': {'value': {'x': 1, 'y': 2}},
        },
    )
    assert response.status_code == 200, response.content

    check = client.get(f'/nodes/{response.json()["data"]["id"]}/attributes')
    assert check.status_code == 200, check.content
    attributes = check.json()['data']['attributes']
    assert attributes['x'] == 1
    assert attributes['y'] == 2


def test_create_node_reject_both_attributes_and_args(client: TestClient):
    """Test creating a node with both attributes and args is rejected."""
    response = client.post(
        '/nodes',
        json={
            'node_type': 'data.core.dict.Dict.',
            'attributes': {'value': {'x': 1}},
            'args': {'value': {'y': 2}},
        },
    )
    assert response.status_code == 422, response.content


def test_create_node_constructor_not_supported(client: TestClient):
    """Test constructor payload for unsupported type returns concise validation error."""
    response = client.post(
        '/nodes/constructor',
        json={
            'node_type': 'data.core.int.Int.',
            'args': {'value': 42},
        },
    )
    assert response.status_code == 422, response.content
    detail = response.json()['errors'][0]['detail']
    assert "'data.core.int.Int.' does not support constructor" in detail


@pytest.mark.anyio
async def test_create_code(async_client: AsyncClient, default_computers: list[str]):
    """Test creating a new Code."""
    for comp_id in default_computers:
        computer = orm.load_computer(comp_id)
        response = await async_client.post(
            '/nodes',
            json={
                'node_type': 'data.core.code.installed.InstalledCode.',
                'label': 'test_code',
                'description': 'Test code',
                'computer': computer.pk,
                'attributes': {
                    'filepath_executable': '/bin/true',
                    'input_plugin': 'core.arithmetic.add',
                    'prepend_text': 'echo setup',
                    'append_text': 'echo cleanup',
                    'use_double_quotes': True,
                },
            },
        )
        assert response.status_code == 200, response.content
        code = orm.load_node(response.json()['data']['id'])
        assert code.computer.uuid == comp_id
        assert code.description == 'Test code'
        assert code.filepath_executable.as_posix() == '/bin/true'
        assert code.default_calc_job_plugin == 'core.arithmetic.add'
        assert code.prepend_text == 'echo setup'
        assert code.append_text == 'echo cleanup'
        assert code.use_double_quotes is True


def test_create_list(client: TestClient):
    """Test creating a new list."""
    response = client.post(
        '/nodes',
        json={
            'node_type': 'data.core.list.List.',
            'attributes': {'value': [2, 3]},
        },
    )
    assert response.status_code == 200, response.content


def test_create_int(client: TestClient):
    """Test creating a new Int."""
    response = client.post(
        '/nodes',
        json={
            'node_type': 'data.core.int.Int.',
            'attributes': {'value': 6},
        },
    )
    assert response.status_code == 200, response.content


def test_create_float(client: TestClient):
    """Test creating a new Float."""
    response = client.post(
        '/nodes',
        json={
            'node_type': 'data.core.float.Float.',
            'attributes': {'value': 6.6},
        },
    )
    assert response.status_code == 200, response.content


def test_create_string(client: TestClient):
    """Test creating a new string."""
    response = client.post(
        '/nodes',
        json={
            'node_type': 'data.core.str.Str.',
            'attributes': {'value': 'test_string'},
        },
    )
    assert response.status_code == 200, response.content


def test_create_bool(client: TestClient):
    """Test creating a new Bool."""
    response = client.post(
        '/nodes',
        json={
            'node_type': 'data.core.bool.Bool.',
            'attributes': {'value': True},
        },
    )
    assert response.status_code == 200, response.content


def test_create_structure_data(client: TestClient):
    """Test creating a new StructureData."""
    response = client.post(
        '/nodes',
        json={
            'node_type': 'data.core.structure.StructureData.',
            'description': '',
            'attributes': {
                'cell': [
                    [1.0, 0.0, 0.0],
                    [0.0, 1.0, 0.0],
                    [0.0, 0.0, 1.0],
                ],
                'pbc1': True,
                'pbc2': True,
                'pbc3': True,
                'kinds': [
                    {
                        'name': 'H',
                        'mass': 1.00784,
                        'symbols': ['H'],
                        'weights': [1.0],
                    }
                ],
                'sites': [
                    {
                        'position': [0.0, 0.0, 0.0],
                        'kind_name': 'H',
                    },
                    {
                        'position': [0.5, 0.5, 0.5],
                        'kind_name': 'H',
                    },
                ],
            },
        },
    )
    assert response.status_code == 200, response.content


def test_create_single_file(client: TestClient):
    """Testing file upload"""
    files = [
        (
            'files',
            (
                'test_file.txt',
                io.BytesIO(b'Some test strings'),
                'text/plain',
            ),
        )
    ]
    data = {
        'params': json.dumps(
            {
                'node_type': 'data.core.singlefile.SinglefileData.',
            }
        )
    }

    response = client.post('/nodes/file-upload', files=files, data=data)
    assert response.status_code == 200, response.json()

    check = client.get(f'/nodes/{response.json()["data"]["id"]}/repo/metadata')
    assert check.status_code == 200, check.content
    metadata = check.json()['data']['attributes']
    assert 'test_file.txt' in metadata
    assert metadata['test_file.txt']['type'] == 'FILE'
    assert metadata['test_file.txt']['size'] == len(b'Some test strings')
    assert metadata['test_file.txt']['binary'] is False


def test_create_single_file_binary(client: TestClient):
    """Testing binary file upload"""
    binary_content = b'\x00\x01\x02\x03\x04\x05\x06\x07\x08\x09'
    files = [
        (
            'files',
            (
                'binary_file.bin',
                io.BytesIO(binary_content),
                'application/octet-stream',
            ),
        )
    ]
    data = {
        'params': json.dumps(
            {
                'node_type': 'data.core.singlefile.SinglefileData.',
            }
        )
    }

    response = client.post('/nodes/file-upload', files=files, data=data)
    assert response.status_code == 200, response.json()

    check = client.get(f'/nodes/{response.json()["data"]["id"]}/repo/metadata')
    assert check.status_code == 200, check.content
    metadata = check.json()['data']['attributes']
    assert 'binary_file.bin' in metadata
    assert metadata['binary_file.bin']['type'] == 'FILE'
    assert metadata['binary_file.bin']['size'] == len(binary_content)
    assert metadata['binary_file.bin']['binary'] is True


def test_create_folder_data(client: TestClient):
    """Testing folder upload"""
    files = [
        (
            'files',
            (
                'folder/file1.txt',
                io.BytesIO(b'Content of file 1'),
                'text/plain',
            ),
        ),
        (
            'files',
            (
                'folder/file2.txt',
                io.BytesIO(b'Content of file 2'),
                'text/plain',
            ),
        ),
    ]
    data = {
        'params': json.dumps(
            {
                'node_type': 'data.core.folder.FolderData.',
            }
        )
    }

    response = client.post('/nodes/file-upload', files=files, data=data)
    assert response.status_code == 200, response.json()

    check = client.get(f'/nodes/{response.json()["data"]["id"]}/repo/metadata')
    assert check.status_code == 200, check.content
    metadata = check.json()['data']['attributes']
    assert 'folder' in metadata
    assert metadata['folder']['type'] == 'DIRECTORY'
    assert 'objects' in metadata['folder']
    objects = metadata['folder']['objects']
    assert len(objects) == 2
    for file in files:
        filename = file[1][0].split('/', 1)[1]
        assert filename in objects
        assert objects[filename]['type'] == 'FILE'
        expected_size = len(file[1][1].getvalue())
        assert objects[filename]['size'] == expected_size
        assert objects[filename]['binary'] is False


def test_create_node_with_files_has_zipped_metadata(client: TestClient):
    """Test link for zipped repo content is present when creating node with files."""
    files = [
        (
            'files',
            (
                'file1.txt',
                io.BytesIO(b'Content of file 1'),
                'text/plain',
            ),
        ),
        (
            'files',
            (
                'file2.txt',
                io.BytesIO(b'Content of file 2'),
                'text/plain',
            ),
        ),
    ]
    data = {
        'params': json.dumps(
            {
                'node_type': 'data.core.int.Int.',
                'attributes': {'value': 42},
            }
        )
    }

    response = client.post('/nodes/file-upload', files=files, data=data)
    assert response.status_code == 200, response.json()

    check = client.get(f'/nodes/{response.json()["data"]["id"]}/repo/metadata')
    assert check.status_code == 200, check.content
    metadata = check.json()['data']['attributes']
    assert 'zipped' in metadata
    assert metadata['zipped']['type'] == 'FILE'
    assert metadata['zipped']['binary'] is True
    assert metadata['zipped']['size'] == sum(len(file[1][1].getvalue()) for file in files)


@pytest.mark.parametrize(
    'node_type, value',
    [
        ('data.core.int.Int.', 'test'),
        ('data.core.float.Float.', [1, 2, 3]),
        ('data.core.str.Str.', 5),
    ],
)
def test_create_node_wrong_value(client: TestClient, node_type: str, value: t.Any):
    """Test creating a new node with wrong value."""
    response = client.post(
        '/nodes',
        json={
            'node_type': node_type,
            'attributes': {'value': value},
        },
    )
    assert response.status_code == 422, response.content


def test_create_unknown_entry_point(client: TestClient):
    """Test error message when specifying unknown ``entry_point``."""
    response = client.post(
        '/nodes',
        json={
            'node_type': 'data.core.nonexistent.NonExistentType.',
            'label': 'test_code',
        },
    )
    assert response.status_code == 422, response.content


def test_create_additional_attribute(client: TestClient):
    """Test adding additional properties are rejected."""
    response = client.post(
        '/nodes',
        json={
            'node_type': 'data.core.int.Int.',
            'attributes': {
                'value': 5,
                'extra_thing': 'should_not_be_here',
            },
        },
    )
    assert response.status_code == 422, response.content


def test_create_bool_with_extra(client: TestClient):
    """Test creating a new Bool with extra."""
    response = client.post(
        '/nodes',
        json={
            'node_type': 'data.core.bool.Bool.',
            'attributes': {'value': True},
            'extras': {'extra_one': 'value_1', 'extra_two': 'value_2'},
        },
    )
    assert response.status_code == 200, response.content

    # We exclude extras from the node response, so we check by retrieving them separately
    check = client.get(f'/nodes/{response.json()["data"]["id"]}/extras')
    assert check.status_code == 200, check.content
    extras = check.json()['data']['attributes']
    assert extras['extra_one'] == 'value_1'
    assert extras['extra_two'] == 'value_2'


def test_update_node(client: TestClient, default_nodes: list[str | None]):
    """Test updating an existing node."""
    node_id = default_nodes[0]
    response = client.patch(
        f'/nodes/{node_id}',
        json={
            'label': 'updated_label',
            'description': 'updated_description',
            'extras': {'new_extra': 'new_value'},
        },
    )
    assert response.status_code == 200, response.content
    data = response.json()['data']
    assert data['attributes']['label'] == 'updated_label'
    assert data['attributes']['description'] == 'updated_description'

    check_extras = client.get(f'/nodes/{node_id}/extras')
    assert check_extras.status_code == 200, check_extras.content
    extras = check_extras.json()['data']['attributes']
    assert extras['new_extra'] == 'new_value'


def test_update_node_clears_fields_and_preserves_omitted_values(client: TestClient):
    """Empty strings clear metadata while omitted fields and other extras remain unchanged."""
    node = orm.Int(1).store()
    node.label = 'original label'
    node.description = 'original description'
    node.base.extras.set_many({'keep': 1, 'replace': 2})

    response = client.patch(f'/nodes/{node.uuid}', json={'label': '', 'extras': {'replace': None}})
    assert response.status_code == 200, response.text
    attributes = response.json()['data']['attributes']
    assert attributes['label'] == ''
    assert attributes['description'] == 'original description'

    response = client.patch(f'/nodes/{node.pk}', json={'description': ''})
    assert response.status_code == 200, response.text
    attributes = response.json()['data']['attributes']
    assert attributes['label'] == ''
    assert attributes['description'] == ''

    response = client.get(f'/nodes/{node.uuid}/extras')
    assert response.status_code == 200, response.text
    assert response.json()['data']['attributes']['keep'] == 1
    extras = orm.load_node(node.uuid).base.extras.all
    assert extras['keep'] == 1
    assert extras['replace'] is None


@pytest.mark.anyio
async def test_get_download_node(async_client: AsyncClient, array_data_node: orm.ArrayData):
    """Test download node /nodes/{nodes_id}/download.
    The async client is needed to avoid an error caused by an I/O operation on closed file"""

    # Test that array is correctly downloaded as json
    response = await async_client.get(f'/nodes/{array_data_node.uuid}/download?format=json')
    assert response.status_code == 200, response.json()
    assert response.json()['default'] == array_data_node.get_array().tolist()

    # Test exception when wrong download format given
    response = await async_client.get(f'/nodes/{array_data_node.uuid}/download?format=cif')
    assert response.status_code == 422, response.json()
    assert 'format cif is not supported' in response.json()['errors'][0]['detail']

    # Test exception when no download format given
    response = await async_client.get(f'/nodes/{array_data_node.uuid}/download')
    assert response.status_code == 422, response.json()
    assert 'Please specify the download format' in response.json()['errors'][0]['detail']


@pytest.mark.usefixtures('default_nodes')
@pytest.mark.anyio
async def test_get_statistics(async_client: AsyncClient):
    """Test get statistics for nodes."""

    from datetime import datetime

    default_user_reference_json = {
        'total': 4,
        'types': {
            'data.core.float.Float.': 1,
            'data.core.str.Str.': 1,
            'data.core.bool.Bool.': 1,
            'data.core.int.Int.': 1,
        },
        'ctime_by_day': {datetime.today().strftime('%Y-%m-%d'): 4},
    }

    # Test without specifying user, should use default user
    response = await async_client.get('/nodes/statistics')
    assert response.status_code == 200, response.json()
    assert response.json() == default_user_reference_json

    # Test that the output is the same when we use the pk of the default user
    from aiida import orm

    default_user_pk = orm.User(email='').collection.get_default().pk
    response = await async_client.get(f'/nodes/statistics?user={default_user_pk}')
    assert response.status_code == 200, response.json()
    assert response.json() == default_user_reference_json

    # Test empty response for nonexisting user
    response = await async_client.get('/nodes/statistics?user=99999')
    assert response.status_code == 200, response.json()
    assert response.json() == {'total': 0, 'types': {}, 'ctime_by_day': {}}
