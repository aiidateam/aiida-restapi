"""Test the /processes endpoints."""

import asyncio
import io
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event
from types import SimpleNamespace
from unittest.mock import patch
from zipfile import ZipFile

import pytest
from aiida import orm
from aiida.common.links import LinkType
from aiida.engine import ProcessState
from aiida.manage import get_manager
from fastapi.testclient import TestClient
from httpx import AsyncClient

from aiida_restapi.common.session import storage_session
from aiida_restapi.models.process import ProcessSubmission
from aiida_restapi.services import process as process_service


def test_storage_operations_serialize_and_isolate_cached_user() -> None:
    """Concurrent workers must not share an attached cached AiiDA user."""
    storage = get_manager().get_profile_storage()
    session = storage.get_session()
    pool = session.get_bind().pool
    session.close()
    entered_first = Event()
    release_first = Event()
    attempting_second = Event()
    entered_second = Event()

    def first():
        with storage_session():
            orm.Int(1).store()
            entered_first.set()
            assert release_first.wait(timeout=10)

    def second():
        assert entered_first.wait(timeout=10)
        attempting_second.set()
        with storage_session():
            entered_second.set()
            orm.Int(2).store()

    with ThreadPoolExecutor(max_workers=2) as executor:
        first_result = executor.submit(first)
        second_result = executor.submit(second)
        try:
            assert attempting_second.wait(timeout=10)
            assert not entered_second.wait(timeout=0.2)
        finally:
            release_first.set()
        first_result.result(timeout=10)
        second_result.result(timeout=10)
    assert pool.checkedout() == 0


def test_nested_storage_scope_keeps_outer_session_open() -> None:
    storage = get_manager().get_profile_storage()
    session = storage.get_session()
    session.close()
    with storage_session():
        node = orm.Int(3).store()
        with storage_session():
            assert orm.load_node(node.uuid).value == 3
        assert node.label == ''
    assert session.get_bind().pool.checkedout() == 0


@pytest.mark.anyio
async def test_concurrent_process_status_requests_release_connections(async_client: AsyncClient) -> None:
    """Simultaneous requests must release their worker connections."""
    process = orm.WorkChainNode().store()
    identifier = process.uuid
    storage = get_manager().get_profile_storage()
    session = storage.get_session()
    pool = session.get_bind().pool
    session.close()
    responses = await asyncio.gather(*(async_client.get(f'/processes/{identifier}/status') for _ in range(16)))
    assert [response.status_code for response in responses] == [200] * 16
    assert pool.checkedout() == 0


@pytest.mark.anyio
async def test_failed_process_status_request_releases_connection(async_client: AsyncClient) -> None:
    """An error raised after a database lookup also releases the worker's connection."""
    storage = get_manager().get_profile_storage()
    session = storage.get_session()
    pool = session.get_bind().pool
    session.close()

    response = await async_client.get('/processes/999999999/status')

    assert response.status_code == 404
    assert pool.checkedout() == 0


@pytest.mark.anyio
@pytest.mark.parametrize('fails', [False, True])
async def test_submission_releases_connection(async_client: AsyncClient, monkeypatch, fails: bool) -> None:
    """Submission must release its session on successful and failed operations."""
    identifier = orm.WorkChainNode().store().uuid
    session = get_manager().get_profile_storage().get_session()
    pool = session.get_bind().pool
    session.close()

    def submit(_submission):
        node = orm.load_node(identifier)
        if fails:
            raise ValueError('submission failed')
        return node

    monkeypatch.setattr(process_service, 'submit', submit)
    try:
        if fails:
            with pytest.raises(ValueError, match='submission failed'):
                await async_client.post('/processes', json={'entry_point': 'unused', 'inputs': {}})
        else:
            response = await async_client.post('/processes', json={'entry_point': 'unused', 'inputs': {}})
            assert response.status_code == 201
            assert response.json()['data']['id'] == identifier
        assert pool.checkedout() == 0
    finally:
        session.close()


@pytest.mark.anyio
async def test_dump_process(async_client: AsyncClient, download_directory: Path) -> None:
    """Raw exports include called CalcJob input and retrieved output files."""
    workflow = orm.WorkChainNode().store()
    workflow.base.attributes.set('process_label', 'TestWorkflow')
    calculation = orm.CalcJobNode()
    calculation.base.attributes.set('process_label', 'TestCalculation')
    calculation.base.repository.put_object_from_filelike(io.BytesIO(b'PW input'), 'aiida.in')
    calculation.base.links.add_incoming(workflow, link_type=LinkType.CALL_CALC, link_label='pw')
    calculation.store()
    retrieved = orm.FolderData()
    retrieved.base.repository.put_object_from_filelike(io.BytesIO(b'PW output'), 'aiida.out')
    retrieved.base.links.add_incoming(calculation, link_type=LinkType.CREATE, link_label='retrieved')
    retrieved.store()
    for process in (calculation, workflow):
        process.set_process_state(ProcessState.FINISHED)
        process.set_exit_status(0)
        process.seal()

    response = await async_client.get(f'/processes/{workflow.uuid}/dump')

    assert response.status_code == 200
    assert response.headers['content-type'] == 'application/zip'
    assert f'{workflow.uuid}_raw.zip' in response.headers['content-disposition']
    assert list(download_directory.iterdir()) == []
    with ZipFile(io.BytesIO(response.content)) as archive:
        inputs = [name for name in archive.namelist() if name.endswith('/aiida.in')]
        outputs = [name for name in archive.namelist() if name.endswith('/aiida.out')]
        assert len(inputs) == len(outputs) == 1
        assert archive.read(inputs[0]) == b'PW input'
        assert archive.read(outputs[0]) == b'PW output'


@pytest.mark.anyio
@pytest.mark.parametrize(
    'node_type,state',
    [(orm.Int, None), (orm.WorkChainNode, ProcessState.RUNNING), (orm.WorkChainNode, ProcessState.FINISHED)],
)
async def test_dump_rejects_nonterminal_or_nonprocess_nodes(
    async_client: AsyncClient, node_type: type[orm.Node], state: ProcessState | None, download_directory: Path
) -> None:
    """Raw export is only available for terminated, sealed processes."""
    node = node_type().store()
    if isinstance(node, orm.ProcessNode) and state is not None:
        node.set_process_state(state)
    response = await async_client.get(f'/processes/{node.uuid}/dump')
    assert response.status_code == 422
    assert response.json()['errors'][0]['title'] == 'InvalidOperation'
    assert list(download_directory.iterdir()) == []


@pytest.mark.anyio
async def test_dump_missing_process(async_client: AsyncClient, download_directory: Path) -> None:
    response = await async_client.get('/processes/00000000-0000-0000-0000-000000000000/dump')
    assert response.status_code == 404
    assert response.json()['errors']
    assert list(download_directory.iterdir()) == []


@pytest.mark.anyio
async def test_dump_cleans_up_failed_exports(
    async_client: AsyncClient, download_directory: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Partially generated simulation dumps are removed if export fails."""
    node = orm.WorkChainNode().store()
    node.set_process_state(ProcessState.FINISHED)
    node.seal()

    def fail_dump(self: orm.ProcessNode, output_path: Path) -> Path:
        output_path.mkdir()
        (output_path / 'partial').write_bytes(b'partial dump')
        raise OSError('Export disk is full')

    monkeypatch.setattr(orm.ProcessNode, 'dump', fail_dump)
    with pytest.raises(OSError, match='Export disk is full'):
        await async_client.get(f'/processes/{node.uuid}/dump')
    assert list(download_directory.iterdir()) == []


def test_dump_available_in_read_only_mode(read_only_app) -> None:
    node = orm.WorkChainNode().store()
    node.set_process_state(ProcessState.KILLED)
    node.seal()
    with TestClient(read_only_app) as client:
        response = client.get(f'/processes/{node.uuid}/dump')
    assert response.status_code == 200
    assert response.headers['content-type'] == 'application/zip'
    with ZipFile(io.BytesIO(response.content)) as archive:
        assert archive.namelist()


def test_submitted_process_keeps_uuid_inputs_unresolved():
    inputs = {
        'structure.uuid': 'structure-uuid',
        'pseudos': {'Si.uuid': 'pseudo-uuid'},
    }

    with patch('aiida_restapi.services.process.orm.load_node') as load_node:
        process = ProcessSubmission(
            entry_point='aiida.workflows:aiidalab_qe.app',
            inputs=inputs,
        )

    load_node.assert_not_called()
    assert process.inputs == inputs


def test_process_input_resolution_recurses_into_uuid_references():
    structure = object()
    pseudo = object()
    inputs = {
        'structure.uuid': 'structure-uuid',
        'pseudos': {'Si.uuid': 'pseudo-uuid'},
    }

    with patch(
        'aiida_restapi.services.process.orm.load_node',
        side_effect=[structure, pseudo],
    ) as load_node:
        assert process_service._resolve_inputs(inputs) == {
            'structure': structure,
            'pseudos': {'Si': pseudo},
        }

    assert load_node.call_count == 2


@pytest.mark.anyio
async def test_submit_resolves_uuid_inputs_in_route(async_client, default_test_add_process):
    code_id, x_id, y_id = default_test_add_process
    submitted_inputs = {}

    def submit(*_args, **kwargs):
        submitted_inputs.update({key: value.uuid for key, value in kwargs.items()})
        return orm.load_node(x_id)

    with patch(
        'aiida_restapi.services.process.engine.submit',
        side_effect=submit,
    ):
        response = await async_client.post(
            '/processes',
            json={
                'entry_point': 'aiida.calculations:core.arithmetic.add',
                'inputs': {
                    'code.uuid': code_id,
                    'x.uuid': x_id,
                    'y.uuid': y_id,
                },
            },
        )

    assert response.status_code == 201
    assert submitted_inputs == {'code': code_id, 'x': x_id, 'y': y_id}


@pytest.mark.anyio
async def test_add_process(async_client: AsyncClient, default_test_add_process: list[str]):
    """Test adding new process"""
    code_id, x_id, y_id = default_test_add_process
    with patch(
        'aiida_restapi.services.process.engine.submit',
        side_effect=lambda *_args, **_kwargs: orm.load_node(x_id),
    ):
        response = await async_client.post(
            '/processes',
            json={
                'label': 'test_new_process',
                'entry_point': 'aiida.calculations:core.arithmetic.add',
                'inputs': {
                    'code.uuid': code_id,
                    'x.uuid': x_id,
                    'y.uuid': y_id,
                    'metadata': {
                        'description': 'Test job submission with the add plugin',
                    },
                },
            },
        )
    assert response.status_code == 201


def test_add_process_invalid_entry_point(client: TestClient, default_test_add_process: list[str]):
    """Test adding new process with invalid entry point"""
    code_id, x_id, y_id = default_test_add_process
    response = client.post(
        '/processes',
        json={
            'label': 'test_new_process',
            'entry_point': 'wrong_entry_point',
            'inputs': {
                'code.uuid': code_id,
                'x.uuid': x_id,
                'y.uuid': y_id,
                'metadata': {
                    'description': 'Test job submission with the add plugin',
                },
            },
        },
    )
    assert response.status_code == 422


def test_add_process_invalid_node_id(client: TestClient, default_test_add_process):
    """Test adding new process with invalid Node ID"""
    code_id, x_id, _ = default_test_add_process
    response = client.post(
        '/processes',
        json={
            'label': 'test_new_process',
            'entry_point': 'aiida.calculations:core.arithmetic.add',
            'inputs': {
                'code.uuid': code_id,
                'x.uuid': x_id,
                'y.uuid': '891a9efa-f90e-11eb-9a03-0242ac130003',
                'metadata': {
                    'description': 'Test job submission with the add plugin',
                },
            },
        },
    )
    assert response.status_code == 404
    error = response.json()['errors'][0]
    assert 'no Node found with UUID<891a9efa-f90e-11eb-9a03-0242ac130003>' in error['detail']


@pytest.mark.anyio
async def test_add_process_nested_inputs(async_client: AsyncClient, default_test_add_process):
    """Test adding new process that has nested inputs"""
    code_id, _, _ = default_test_add_process
    template = orm.Dict(
        {
            'files_to_copy': [('file', 'file.txt')],
        }
    ).store()
    single_file = orm.SinglefileData(io.StringIO('content')).store()
    template_uuid = template.uuid
    submitted_inputs = {}

    def submit(*_args, **kwargs):
        submitted_inputs['template'] = kwargs['template'].uuid
        submitted_inputs['file'] = kwargs['files']['file'].uuid
        return orm.load_node(template_uuid)

    with patch(
        'aiida_restapi.services.process.engine.submit',
        side_effect=submit,
    ):
        response = await async_client.post(
            '/processes',
            json={
                'label': 'test_new_process',
                'entry_point': 'aiida.calculations:core.templatereplacer',
                'inputs': {
                    'code.uuid': code_id,
                    'template.uuid': template.uuid,
                    'files': {'file.uuid': single_file.uuid},
                    'metadata': {
                        'description': 'Test job submission with the add plugin',
                        'options': {'resources': {'num_machines': 1, 'num_mpiprocs_per_machine': 1}},
                    },
                },
            },
        )
    assert submitted_inputs == {'template': template.uuid, 'file': single_file.uuid}
    assert response.status_code == 201


@pytest.mark.parametrize('identifier_type', ['uuid', 'pk'])
def test_process_status_exposes_state_and_paused_flag(client: TestClient, identifier_type: str):
    process = orm.WorkChainNode()
    process.set_process_label('ExampleWorkChain')
    process.set_process_state(ProcessState.WAITING)
    process.pause()
    process.store()

    response = client.get(f'/processes/{getattr(process, identifier_type)}/status')

    assert response.status_code == 200, response.text
    status = response.json()['data']['attributes']
    assert status['process_label'] == 'ExampleWorkChain'
    assert status['process_state'] == 'waiting'
    assert status['paused'] is True


def test_process_scoped_links_include_only_requested_link_types(client: TestClient):
    input_node = orm.Int(1).store()
    process = orm.WorkChainNode()
    process.set_process_label('ExampleWorkChain')
    process.set_process_state(ProcessState.RUNNING)
    process.base.links.add_incoming(
        input_node,
        link_type=LinkType.INPUT_WORK,
        link_label='number',
    )
    process.store()

    output_node = orm.Int(2).store()
    output_node.base.links.add_incoming(
        process,
        link_type=LinkType.RETURN,
        link_label='result',
    )
    child = orm.WorkChainNode()
    child.set_process_state(ProcessState.WAITING)
    child.base.links.add_incoming(
        process,
        link_type=LinkType.CALL_WORK,
        link_label='relax',
    )
    child.store()

    inputs = client.get(f'/processes/{process.uuid}/inputs').json()['data']
    outputs = client.get(f'/processes/{process.uuid}/outputs').json()['data']
    children = client.get(f'/processes/{process.uuid}/children').json()['data']

    assert [(link['attributes']['link_label'], link['attributes']['link_type']) for link in inputs] == [
        ('number', 'input_work'),
    ]
    assert [(link['attributes']['link_label'], link['attributes']['link_type']) for link in outputs] == [
        ('result', 'return'),
    ]
    assert [(link['attributes']['link_label'], link['attributes']['link_type']) for link in children] == [
        ('relax', 'call_work'),
    ]


def test_calcjob_has_no_process_children(client: TestClient):
    calcjob = orm.CalcJobNode(
        process_type='aiida.calculations:core.arithmetic.add',
    ).store()

    response = client.get(f'/processes/{calcjob.uuid}/children')

    assert response.status_code == 200
    assert response.json()['data'] == []


def test_paused_endpoint_returns_only_active_paused_descendants(client: TestClient):
    root = orm.WorkChainNode()
    root.set_process_label('RootWorkChain')
    root.set_process_state(ProcessState.RUNNING)
    root.store()
    paused = orm.WorkChainNode()
    paused.set_process_label('PausedWorkChain')
    paused.set_process_state(ProcessState.WAITING)
    paused.pause()
    paused.base.links.add_incoming(
        root,
        link_type=LinkType.CALL_WORK,
        link_label='paused',
    )
    paused.store()

    response = client.get(f'/processes/{root.uuid}/paused')

    assert response.status_code == 200, response.text
    assert [item['attributes']['process_label'] for item in response.json()['data']] == [
        'PausedWorkChain',
    ]


def test_process_report_returns_jsonapi_log_collection(client: TestClient):
    process = orm.WorkChainNode()
    process.set_process_label('ExampleWorkChain')
    process.set_process_state(ProcessState.RUNNING)
    process.store()

    response = client.get(f'/processes/{process.uuid}/report')

    assert response.status_code == 200
    assert response.json()['data'] == []
    assert response.json()['meta']['total'] == 0


def test_process_report_matches_workchain_report_scope(client: TestClient, create_log):
    root = orm.WorkChainNode().store()
    child = orm.WorkChainNode()
    child.base.links.add_incoming(root, link_type=LinkType.CALL_WORK, link_label='relax')
    child.store()
    nested = orm.WorkChainNode()
    nested.base.links.add_incoming(child, link_type=LinkType.CALL_WORK, link_label='scf')
    nested.store()
    calcjob = orm.CalcJobNode(process_type='aiida.calculations:core.arithmetic.add')
    calcjob.base.links.add_incoming(child, link_type=LinkType.CALL_CALC, link_label='pw')
    calcjob.store()

    create_log(message='root report', level_name='REPORT', node=root)
    create_log(message='child report', level_name='REPORT', node=child)
    create_log(message='nested report', level_name='REPORT', node=nested)
    create_log(message='child debug', level_name='DEBUG', node=child)
    create_log(message='calcjob report', level_name='REPORT', node=calcjob)

    response = client.get(f'/processes/{root.uuid}/report')

    assert response.status_code == 200, response.text
    assert {entry['attributes']['message'] for entry in response.json()['data']} == {
        'root report',
        'child report',
        'nested report',
    }


def test_process_play_calls_aiida_control_api(client: TestClient):
    process = orm.WorkChainNode()
    process.set_process_label('PausedWorkChain')
    process.set_process_state(ProcessState.WAITING)
    process.store()
    process.pause()

    with (
        patch('aiida_restapi.services.process.get_daemon_client') as get_daemon_client,
        patch('aiida_restapi.services.process.control.play_processes') as play_processes,
    ):
        get_daemon_client.return_value.is_daemon_running = True
        response = client.post(f'/processes/{process.uuid}/play')

    assert response.status_code == 200
    play_processes.assert_called_once_with([process])
    assert response.json()['data']['attributes']['action'] == 'play'


@pytest.mark.parametrize(
    ('action', 'state', 'force'),
    [
        ('pause', ProcessState.RUNNING, False),
        ('kill', ProcessState.RUNNING, True),
    ],
)
def test_process_control_actions_call_aiida_control_api(
    client: TestClient,
    action: str,
    state: ProcessState,
    force: bool,
):
    process = orm.WorkChainNode()
    process.set_process_label('ExampleWorkChain')
    process.set_process_state(state)
    process.store()

    with (
        patch('aiida_restapi.services.process.get_daemon_client') as get_daemon_client,
        patch(f'aiida_restapi.services.process.control.{action}_processes') as control_action,
    ):
        get_daemon_client.return_value.is_daemon_running = True
        response = client.post(
            f'/processes/{process.uuid}/{action}',
            params={'force': 'true'} if force else None,
        )

    assert response.status_code == 200
    assert response.json()['data']['attributes']['action'] == action
    control_action.assert_called_once()
    assert control_action.call_args.args == ([process],)
    if action == 'kill':
        assert control_action.call_args.kwargs['force'] is True


def test_calcjob_output_route_returns_jsonapi_output_chunk(client: TestClient):
    calcjob = orm.CalcJobNode(
        process_type='aiida.calculations:core.arithmetic.add',
    ).store()
    content = (b'line 2\n', 7, 14, False, False, True)

    with (
        patch('aiida_restapi.services.process.orm.load_node', return_value=calcjob),
        patch(
            'aiida_restapi.services.process._read_output_file',
            return_value=content,
        ),
    ):
        response = client.get(
            f'/processes/calculations/{calcjob.uuid}/output',
            params={'path': 'pw.out', 'offset': 7, 'limit': 32},
        )

    assert response.status_code == 200
    assert response.json()['data'] == {
        'id': str(calcjob.uuid),
        'type': 'calcjob-output',
        'attributes': {
            'filename': 'pw.out',
            'content': 'line 2\n',
            'offset': 7,
            'next_offset': 14,
            'total_size': 14,
            'available': True,
            'complete': False,
            'reset': False,
        },
    }


def test_calcjob_output_route_defaults_to_full_output_snapshot(client: TestClient):
    calcjob = orm.CalcJobNode(
        process_type='aiida.calculations:core.arithmetic.add',
    ).store()
    content = (b'line 1\nline 2\n', 0, 14, False, False, True)

    with (
        patch('aiida_restapi.services.process.orm.load_node', return_value=calcjob),
        patch(
            'aiida_restapi.services.process._read_output_file',
            return_value=content,
        ) as read_output_file,
    ):
        response = client.get(
            f'/processes/calculations/{calcjob.uuid}/output',
            params={'path': 'pw.out'},
        )

    assert response.status_code == 200
    read_output_file.assert_called_once_with(calcjob, 'pw.out', 0, None)
    assert response.json()['data']['attributes'] == {
        'filename': 'pw.out',
        'content': 'line 1\nline 2\n',
        'offset': 0,
        'next_offset': 14,
        'total_size': 14,
        'available': True,
        'complete': False,
        'reset': False,
    }


def test_calcfunction_output_is_rejected(client: TestClient):
    calcfunction = orm.CalcFunctionNode().store()

    with patch(
        'aiida_restapi.services.process.orm.load_node',
        return_value=calcfunction,
    ):
        response = client.get(
            f'/processes/calculations/{calcfunction.uuid}/output',
            params={'path': 'output.txt'},
        )

    assert response.status_code == 422
    assert 'is not a CalcJob' in response.json()['errors'][0]['detail']


def test_calcjob_output_reader_returns_requested_byte_chunk():
    class RemoteFolder:
        def getfile(self, filename: str, destination: str):
            assert filename == 'pw.out'
            Path(destination).write_bytes(b'abcdef')

    calcjob = SimpleNamespace(
        outputs=SimpleNamespace(remote_folder=RemoteFolder()),
        is_sealed=False,
    )

    content, offset, total_size, complete, reset, available = process_service._read_output_file(
        calcjob,
        'pw.out',
        2,
        3,
    )

    assert (content, offset, total_size, complete, reset, available) == (
        b'cde',
        2,
        6,
        False,
        False,
        True,
    )

    content, offset, total_size, complete, reset, available = process_service._read_output_file(
        calcjob,
        'pw.out',
        0,
        None,
    )

    assert (content, offset, total_size, complete, reset, available) == (
        b'abcdef',
        0,
        6,
        False,
        False,
        True,
    )
