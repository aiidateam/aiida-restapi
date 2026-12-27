"""Test the /users endpoint"""

from __future__ import annotations

import pytest
from aiida import orm
from aiida.manage import get_manager
from fastapi.testclient import TestClient
from httpx import AsyncClient


@pytest.mark.anyio
async def test_user_lookup_releases_storage_connection(async_client: AsyncClient):
    """A user lookup must not retain an event-loop or worker-thread connection."""
    session = get_manager().get_profile_storage().get_session()
    pool = session.get_bind().pool
    session.close()
    try:
        response = await async_client.get('/users/default')
        assert response.status_code == 200
        assert pool.checkedout() == 0
    finally:
        session.close()


def test_get_user_schema(client: TestClient):
    """Test retrieving the user schema."""
    response = client.get('/v0/users/schema')
    assert response.status_code == 200
    result = response.json()
    assert 'properties' in result
    assert sorted(result['properties'].keys()) == sorted(orm.User.fields.keys())


def test_get_user_projections(client: TestClient):
    """Test get projections for users."""
    response = client.get('/v0/users/projections')
    assert response.status_code == 200
    assert response.json() == sorted(orm.User.fields.keys())


@pytest.mark.usefixtures('default_users')
def test_get_users(client: TestClient):
    """Test listing existing users.

    Note: Besides the default users set up by the pytest fixture the test profile
    includes a default user.
    """
    response = client.get('/users')
    assert response.status_code == 200
    assert len(response.json()['data']) == 2 + 1


def test_get_default_user(client: TestClient):
    """Test retrieving the default user for the active profile."""
    user = orm.User.collection.get_default()
    assert user is not None
    available_computer = orm.Computer(
        label='available',
        hostname='available.example.org',
        transport_type='core.local',
        scheduler_type='core.direct',
        workdir='/tmp/aiida',
    ).store()
    orm.AuthInfo(computer=available_computer, user=user).store()
    disabled_computer = orm.Computer(
        label='disabled',
        hostname='disabled.example.org',
        transport_type='core.local',
        scheduler_type='core.direct',
        workdir='/tmp/aiida',
    ).store()
    orm.AuthInfo(computer=disabled_computer, user=user, enabled=False).store()
    other_user = orm.User(email='other@example.org').store()
    foreign_computer = orm.Computer(
        label='foreign',
        hostname='foreign.example.org',
        transport_type='core.local',
        scheduler_type='core.direct',
        workdir='/tmp/aiida',
    ).store()
    orm.AuthInfo(computer=foreign_computer, user=other_user).store()

    response = client.get('/users/default')

    assert response.status_code == 200
    assert response.headers['content-type'].startswith('application/vnd.api+json')
    assert response.json()['data']['id'] == str(user.pk)
    assert response.json()['data']['type'] == 'users'
    assert response.json()['meta']['available_computer_uuids'] == [str(available_computer.uuid)]


def test_get_user(client: TestClient, default_users: list[int | None]):
    """Test retrieving a single user."""
    for user_id in default_users:
        response = client.get(f'/users/{user_id}')
        assert response.status_code == 200


@pytest.mark.anyio
async def test_create_user(async_client: AsyncClient):
    """Test creating a new user."""
    response = await async_client.post('/users', json={'first_name': 'New', 'email': 'aiida@localhost'})
    assert response.status_code == 200, response.content
    attributes = response.json()['data']['attributes']
    assert attributes['first_name'] == 'New'
    assert attributes['email'] == 'aiida@localhost'
