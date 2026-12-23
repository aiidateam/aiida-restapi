"""Tests for comment CRUD and node relationships."""

from aiida import orm
from fastapi.testclient import TestClient
from pytest import MonkeyPatch


def test_comment_crud_and_relationships(client: TestClient):
    """Comments use the default user and remain connected to their node."""
    node = orm.Int(1).store()
    user = orm.User.collection.get_default()
    response = client.post('/comments', json={'node': node.uuid, 'content': 'Initial comment'})
    assert response.status_code == 200
    data = response.json()['data']
    comment_uuid = data['id']
    assert data['attributes']['content'] == 'Initial comment'
    assert data['relationships']['user']['data'] == {'type': 'users', 'id': str(user.pk)}
    assert data['relationships']['node']['data'] == {'type': 'nodes', 'id': node.uuid}
    assert data['relationships']['node']['links']['related'].endswith(f'/comments/{comment_uuid}/node')
    comment = orm.Comment.collection.get(uuid=comment_uuid)
    assert comment.user.pk == user.pk
    assert comment.node.pk == node.pk

    response = client.get(f'/comments/{comment.pk}', params={'include': 'node,user'})
    assert response.status_code == 200
    assert {(item['type'], item['id']) for item in response.json()['included']} == {
        ('nodes', node.uuid),
        ('users', str(user.pk)),
    }
    response = client.get(f'/comments/{comment_uuid}/node')
    assert response.status_code == 200
    assert response.json()['data']['id'] == node.uuid
    response = client.get(f'/nodes/{node.uuid}')
    assert response.json()['data']['relationships']['comments']['links']['related'].endswith(
        f'/nodes/{node.uuid}/comments'
    )

    response = client.patch(f'/comments/{comment_uuid}', json={'content': ''})
    assert response.status_code == 200
    assert response.json()['data']['attributes']['content'] == ''
    assert orm.Comment.collection.get(uuid=comment_uuid).content == ''
    assert client.patch(f'/comments/{comment_uuid}', json={'content': 'text', 'user': user.pk}).status_code == 422
    assert client.patch(f'/comments/{comment_uuid}', json={}).status_code == 422

    assert client.delete(f'/comments/{comment_uuid}').status_code == 204
    assert client.get(f'/comments/{comment_uuid}').status_code == 404
    assert orm.load_node(node.uuid)


def test_comment_collections_and_validation(client: TestClient):
    """Comment collections support filtering, pagination, and parent scoping."""
    node = orm.Int(1).store()
    other = orm.Int(2).store()
    first = node.base.comments.add('first')
    second = node.base.comments.add('second')
    other.base.comments.add('other')

    response = client.get('/comments', params={'filter[content]': 'second'})
    assert response.status_code == 200
    assert [item['id'] for item in response.json()['data']] == [second.uuid]
    response = client.get(f'/nodes/{node.pk}/comments', params={'page[limit]': 1, 'sort': 'pk'})
    assert response.status_code == 200
    assert [item['id'] for item in response.json()['data']] == [first.uuid]
    assert response.json()['meta']['total'] == 2
    response = client.get(f'/nodes/{node.uuid}/comments', params={'page[offset]': 1, 'sort': 'pk'})
    assert [item['id'] for item in response.json()['data']] == [second.uuid]
    response = client.get(f'/nodes/{node.uuid}/comments', params={'include': 'node,user'})
    assert response.status_code == 200
    assert {(item['type'], item['id']) for item in response.json()['included']} == {
        ('nodes', node.uuid),
        ('users', str(orm.User.collection.get_default().pk)),
    }

    assert client.get('/nodes/999999999/comments').status_code == 404
    assert client.get('/comments/999999999/node').status_code == 404
    assert client.post('/comments', json={'node': 999999999, 'content': 'x'}).status_code == 404
    assert client.post('/comments', json={'node': node.uuid, 'content': 'x', 'user': 1}).status_code == 422
    assert client.delete('/comments/999999999').status_code == 404


def test_comment_routes_in_read_only_mode(read_only_app):
    """Comment reads remain available but writes are not mounted."""
    node = orm.Int(1).store()
    comment = node.base.comments.add('read only')
    with TestClient(read_only_app) as client:
        assert client.get(f'/comments/{comment.uuid}').status_code == 200
        assert client.get(f'/nodes/{node.uuid}/comments').status_code == 200
        assert client.get(f'/comments/{comment.uuid}/node').status_code == 200
        assert client.post('/comments', json={'node': node.uuid, 'content': 'x'}).status_code in (404, 405)
        assert client.patch(f'/comments/{comment.uuid}', json={'content': 'x'}).status_code in (404, 405)
        assert client.delete(f'/comments/{comment.uuid}').status_code in (404, 405)


def test_comment_creation_requires_default_user(client: TestClient, monkeypatch: MonkeyPatch):
    """Missing default users fail explicitly without creating a comment."""
    node = orm.Int(1).store()
    monkeypatch.setattr('aiida_restapi.services.user.get_profile', lambda: None)
    response = client.post('/comments', json={'node': node.uuid, 'content': 'text'})
    assert response.status_code == 404
    assert orm.Comment.collection.count() == 0
