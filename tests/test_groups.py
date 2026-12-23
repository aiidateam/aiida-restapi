"""Test the /groups endpoint"""

from __future__ import annotations

from uuid import uuid4

import pytest
from aiida import orm
from aiida.manage import get_manager
from aiida.storage.sqlite_dos.backend import SqliteDosStorage
from fastapi.testclient import TestClient

from aiida_restapi.routers import groups


@pytest.fixture
def rollback_sqlite_test_session():
    """Release a SQLite transaction in the calling test or request thread."""

    def rollback():
        storage = get_manager().get_profile_storage()
        if isinstance(storage, SqliteDosStorage):
            storage.get_session().rollback()

    return rollback


def test_get_group_schema(client: TestClient):
    """Test retrieving the group schema."""
    response = client.get('/v0/groups/schema')
    assert response.status_code == 200
    result = response.json()
    assert 'properties' in result
    assert sorted(result['properties'].keys()) == sorted(orm.Group.fields.keys())


def test_get_group_projections(client: TestClient):
    """Test get projections for group."""
    response = client.get('/v0/groups/projections')
    assert response.status_code == 200
    assert response.json() == sorted(orm.Group.fields.keys())


@pytest.mark.usefixtures('default_groups')
def test_get_groups(client: TestClient):
    """Test listing existing groups."""
    response = client.get('/groups')
    assert response.status_code == 200
    assert len(response.json()['data']) == 2


def test_get_group(client: TestClient, default_groups: list[str]):
    """Test retrieving a single group."""
    for group_id in default_groups:
        response = client.get(f'/groups/{group_id}')
        assert response.status_code == 200


def test_get_group_by_pk(client: TestClient):
    """Test retrieving a group by PK."""
    group = orm.Group(label='test_group_pk').store()
    response = client.get(f'/groups/{group.pk}')
    assert response.status_code == 200
    assert response.json()['data']['id'] == group.uuid


def test_get_group_invalid_identifier(client: TestClient):
    """Test invalid identifier format returns 422."""
    response = client.get('/groups/not-a-uuid-or-int')
    assert response.status_code == 422


def test_get_group_user(client: TestClient):
    """Test retrieving the user of a single group."""
    group = orm.Group(label='test_group_user').store()
    response = client.get(f'/groups/{group.uuid}/user')
    assert response.status_code == 200
    assert response.json()['data']['attributes']['email'] == group.user.email


def test_get_group_nodes(client: TestClient, default_nodes: list[str]):
    """Test retrieving nodes of a single group."""
    group = orm.Group(label='test_group_nodes').store()
    group.add_nodes([orm.load_node(node_id) for node_id in default_nodes])
    response = client.get(f'/groups/{group.uuid}/nodes')
    assert response.status_code == 200
    data = response.json()['data']
    returned_node_ids = {item['id'] for item in data}
    assert returned_node_ids == set(default_nodes)


def test_get_group_extras(client: TestClient):
    """Test retrieving extras of a single group."""
    group = orm.Group(label='test_group_extras').store()
    group.base.extras.set('extra_key', 'extra_value')
    response = client.get(f'/groups/{group.uuid}/extras')
    assert response.status_code == 200
    assert response.json()['data']['attributes'] == {'extra_key': 'extra_value'}


def test_create_group(client: TestClient):
    """Test creating a new group."""
    response = client.post('/groups', json={'label': 'test_label_create'})
    assert response.status_code == 200, response.content
    assert response.json()['data']['attributes']['label'] == 'test_label_create'


def test_update_group_merges_extras_and_clears_description(client: TestClient):
    group = orm.Group(label='original', description='description', extras={'keep': 1, 'replace': 2}).store()
    response = client.patch(
        f'/groups/{group.pk}',
        json={'label': 'renamed', 'description': '', 'extras': {'replace': None, 'new': [1, 2]}},
    )
    assert response.status_code == 200, response.text
    refreshed = orm.load_group(group.pk)
    assert refreshed.label == 'renamed'
    assert refreshed.description == ''
    assert refreshed.base.extras.all == {'keep': 1, 'replace': None, 'new': [1, 2]}

    for fields in ({'label': ''}, {'description': None}, {'user': 1}):
        assert client.patch(f'/groups/{group.uuid}', json=fields).status_code == 422


def test_update_group_rejects_duplicate_label_without_partial_changes(client: TestClient):
    orm.Group(label='existing').store()
    group = orm.Group(label='original', description='before').store()
    response = client.patch(f'/groups/{group.uuid}', json={'label': 'existing', 'description': 'after'})
    assert response.status_code == 409, response.text
    refreshed = orm.load_group(group.pk)
    assert (refreshed.label, refreshed.description) == ('original', 'before')


def test_add_remove_and_clear_group_nodes(client: TestClient):
    group = orm.Group(label='group').store()
    first, second, absent = [orm.Int(value).store() for value in (1, 2, 3)]
    group.add_nodes(first)

    response = client.post(f'/groups/{group.uuid}/nodes/add', json={'nodes': [first.pk, second.uuid, first.uuid]})
    assert response.status_code == 200, response.text
    assert response.json()['meta'] == {'added': [second.uuid], 'already_present': [first.uuid]}

    response = client.post(f'/groups/{group.uuid}/nodes/remove', json={'nodes': [first.uuid, absent.pk]})
    assert response.status_code == 200, response.text
    assert response.json()['meta'] == {'removed': [first.uuid], 'absent': [absent.uuid]}
    assert {node.uuid for node in group.nodes} == {second.uuid}

    response = client.post(f'/groups/{group.uuid}/nodes/remove', json={'all_nodes': True})
    assert response.status_code == 200, response.text
    assert response.json()['meta'] == {'removed': [second.uuid], 'absent': []}
    assert list(group.nodes) == []
    assert orm.load_node(first.uuid).uuid == first.uuid


def test_membership_invalid_selections_leave_group_unchanged(client: TestClient):
    group = orm.Group(label='group').store()
    node, absent = [orm.Int(value).store() for value in (1, 2)]
    group.add_nodes(node)
    assert (
        client.post(f'/groups/{group.uuid}/nodes/add', json={'nodes': [absent.uuid, str(uuid4())]}).status_code == 404
    )
    assert client.post(f'/groups/{group.uuid}/nodes/remove', json={'nodes': [absent.uuid]}).status_code == 422
    assert (
        client.post(f'/groups/{group.uuid}/nodes/remove', json={'nodes': [node.uuid], 'all_nodes': True}).status_code
        == 422
    )
    assert client.post(f'/groups/{group.uuid}/nodes/remove', json={}).status_code == 422
    assert client.post(f'/groups/{group.uuid}/nodes/add', json={'nodes': [True]}).status_code == 422
    assert {item.uuid for item in group.nodes} == {node.uuid}


def test_move_group_nodes_reports_partial_selection(client: TestClient):
    source = orm.Group(label='source').store()
    target = orm.Group(label='target').store()
    first, second, absent = [orm.Int(value).store() for value in (1, 2, 3)]
    source.add_nodes([first, second])
    target.add_nodes(first)

    response = client.post(
        f'/groups/{source.uuid}/nodes/move',
        json={'target': target.pk, 'nodes': [first.pk, second.uuid, absent.uuid]},
    )
    assert response.status_code == 200, response.text
    assert response.json()['meta'] == {
        'moved': [first.uuid, second.uuid],
        'absent': [absent.uuid],
        'already_present': [first.uuid],
    }
    assert list(source.nodes) == []
    assert {node.uuid for node in target.nodes} == {first.uuid, second.uuid}


def test_move_all_and_invalid_destination(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    rollback_sqlite_test_session,
):
    move_nodes = groups.service.move_nodes

    def move_with_cleanup(*args, **kwargs):
        try:
            return move_nodes(*args, **kwargs)
        finally:
            # Invalid requests can leave SQLite transactions open in request threads.
            rollback_sqlite_test_session()

    monkeypatch.setattr(groups.service, 'move_nodes', move_with_cleanup)
    source = orm.Group(label='source').store()
    target = orm.Group(label='target').store()
    node = orm.Int(1).store()
    absent = orm.Int(2).store()
    source.add_nodes(node)
    assert (
        client.post(f'/groups/{source.uuid}/nodes/move', json={'target': source.pk, 'all_nodes': True}).status_code
        == 422
    )
    assert (
        client.post(f'/groups/{source.uuid}/nodes/move', json={'target': str(uuid4()), 'all_nodes': True}).status_code
        == 404
    )
    assert (
        client.post(f'/groups/{source.uuid}/nodes/move', json={'target': target.pk, 'nodes': [absent.uuid]}).status_code
        == 422
    )
    assert {item.uuid for item in source.nodes} == {node.uuid}
    source_uuid, target_uuid = source.uuid, target.uuid

    # Release the test thread's SQLite read transaction before the request writes.
    rollback_sqlite_test_session()
    response = client.post(f'/groups/{source_uuid}/nodes/move', json={'target': target_uuid, 'all_nodes': True})
    assert response.status_code == 200, response.text
    assert response.json()['meta']['moved'] == [node.uuid]
    assert list(source.nodes) == []
    assert {item.uuid for item in target.nodes} == {node.uuid}


def test_move_rolls_back_when_destination_add_fails(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, rollback_sqlite_test_session
):
    source = orm.Group(label='source').store()
    target = orm.Group(label='target').store()
    node = orm.Int(1).store()
    source.add_nodes(node)
    source_pk, target_pk, node_uuid = source.pk, target.pk, node.uuid

    def fail_add(self, nodes):
        raise RuntimeError('destination failed')

    move_nodes = groups.service.move_nodes

    def move_with_cleanup(*args, **kwargs):
        try:
            return move_nodes(*args, **kwargs)
        except RuntimeError:
            # Verify the savepoint rollback before cleaning up the outer transaction.
            assert {item.uuid for item in orm.load_group(source_pk).nodes} == {node_uuid}
            assert list(orm.load_group(target_pk).nodes) == []
            raise
        finally:
            # AiiDA leaves the outer SQLite transaction open in the request thread on failure.
            rollback_sqlite_test_session()

    monkeypatch.setattr(groups.service, 'move_nodes', move_with_cleanup)
    monkeypatch.setattr(orm.Group, 'add_nodes', fail_add)
    with pytest.raises(RuntimeError, match='destination failed'):
        client.post(f'/groups/{source.uuid}/nodes/move', json={'target': target.uuid, 'all_nodes': True})
    assert {item.uuid for item in orm.load_group(source.pk).nodes} == {node.uuid}
    assert list(orm.load_group(target.pk).nodes) == []


def test_copy_group_creates_or_merges_membership(client: TestClient):
    source = orm.Group(label='source', description='source description', extras={'source': 1}).store()
    first, second = [orm.Int(value).store() for value in (1, 2)]
    source.add_nodes(first)
    response = client.post(f'/groups/{source.uuid}/copy', json={'label': 'destination'})
    assert response.status_code == 200, response.text
    target = orm.load_group(response.json()['data']['id'])
    assert {node.uuid for node in target.nodes} == {first.uuid}
    assert target.description == ''
    assert target.base.extras.all == {}

    target.add_nodes(second)
    response = client.post(f'/groups/{source.uuid}/copy', json={'label': 'destination'})
    assert response.status_code == 200, response.text
    assert response.json()['data']['id'] == target.uuid
    assert {node.uuid for node in target.nodes} == {first.uuid, second.uuid}


def test_delete_group_preserves_nodes(client: TestClient):
    group = orm.Group(label='group').store()
    node = orm.Int(1).store()
    group.add_nodes(node)
    assert client.delete(f'/groups/{group.uuid}').status_code == 204
    assert client.get(f'/groups/{group.uuid}').status_code == 404
    assert orm.load_node(node.uuid).uuid == node.uuid


def test_group_dump_is_unavailable(client: TestClient):
    group = orm.Group(label='group').store()
    assert client.get(f'/groups/{group.uuid}/dump').status_code == 404


def test_group_write_routes_unavailable_in_read_only_mode(read_only_app):
    group = orm.Group(label='group').store()
    with TestClient(read_only_app) as client:
        assert client.post(f'/groups/{group.uuid}/nodes/add', json={'nodes': [1]}).status_code == 404
        assert client.patch(f'/groups/{group.uuid}', json={'description': ''}).status_code == 405
        assert client.delete(f'/groups/{group.uuid}').status_code == 405
