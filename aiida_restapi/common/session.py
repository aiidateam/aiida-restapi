"""Request execution boundaries for thread-scoped AiiDA storage sessions."""

from collections.abc import Callable, Generator
from contextlib import contextmanager
from functools import wraps
from inspect import iscoroutinefunction
from threading import RLock, local
from typing import Any, ParamSpec, TypeVar

from aiida.manage import get_manager
from aiida.storage.psql_dos.backend import PsqlDosBackend
from fastapi.concurrency import run_in_threadpool
from fastapi.routing import APIRoute

P = ParamSpec('P')
R = TypeVar('R')

_storage_lock = RLock()
_storage_scope = local()


@contextmanager
def storage_session() -> Generator[None, None, None]:
    """Serialize an operation and release its worker's AiiDA SQLAlchemy session.

    The operation must own the worker's session and must not yield control while
    using it. Serialization and cache resets prevent AiiDA's cached default
    user from being shared between worker sessions. Nested scopes share the
    outer session. Other storage backends retain their existing lifecycle.
    """
    with _storage_lock:
        if getattr(_storage_scope, 'active', False):
            yield
            return

        storage = get_manager().get_profile_storage()
        _storage_scope.active = True

        try:
            if isinstance(storage, PsqlDosBackend):
                storage.reset_default_user()
            yield
        finally:
            try:
                if isinstance(storage, PsqlDosBackend):
                    try:
                        storage.get_session().close()
                    finally:
                        storage.reset_default_user()
            finally:
                _storage_scope.active = False


def with_storage_session(function: Callable[P, R]) -> Callable[P, R]:
    """Wrap a synchronous operation that owns its worker's storage session."""

    @wraps(function)
    def wrapped(*args: P.args, **kwargs: P.kwargs) -> R:
        with storage_session():
            return function(*args, **kwargs)

    return wrapped


async def run_in_storage_thread(function: Callable[P, R], *args: P.args, **kwargs: P.kwargs) -> R:
    """Run a complete synchronous AiiDA operation in a session-owning worker.

    The operation must return data that does not require an open storage session.
    """
    return await run_in_threadpool(with_storage_session(function), *args, **kwargs)


class StorageSessionRoute(APIRoute):
    """Close the current worker's session after synchronous endpoint calls.

    Async endpoints must manage their synchronous AiiDA operations explicitly, by wrapping them
    with the `run_in_storage_thread` function.
    """

    def __init__(self, path: str, endpoint: Callable[..., Any], **kwargs: Any) -> None:
        # Wrap synchronous endpoints with storage session management
        if not (iscoroutinefunction(endpoint) or iscoroutinefunction(getattr(endpoint, '__call__', None))):
            endpoint = with_storage_session(endpoint)

        # Asynchronous endpoints are not wrapped and must manage storage sessions explicitly.
        super().__init__(path, endpoint, **kwargs)
