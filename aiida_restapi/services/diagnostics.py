"""Bounded subprocess execution for resource diagnostics."""

from __future__ import annotations

import asyncio
import json
import os
import sys
import tempfile
import threading
import typing as t
from pathlib import Path

import psutil
from aiida import load_profile, orm
from aiida.manage.configuration import get_config

from aiida_restapi.common.exceptions import InvalidRequestError
from aiida_restapi.services import code as code_service
from aiida_restapi.services.computer import ComputerService

TEST_TIMEOUT_SECONDS = 60

_slots = threading.BoundedSemaphore(2)
_computer_service = ComputerService()


class ResourceDiagnosticsBusyError(Exception):
    """The per-worker diagnostic capacity is exhausted."""


def _terminate_tree(pid: int) -> None:
    """Terminate the known worker and descendants by their individual process IDs."""
    try:
        worker = psutil.Process(pid)
        descendants = worker.children(recursive=True)
    except psutil.NoSuchProcess:
        return
    try:
        worker.kill()
    except psutil.NoSuchProcess:
        pass
    for process in reversed(descendants):
        try:
            process.kill()
        except psutil.NoSuchProcess:
            continue


async def run_diagnostics(profile: str, identifier: str, kind: t.Literal['computer', 'code']) -> dict[str, t.Any]:
    """Run a bounded diagnostic worker and report an interrupted operation.

    Cancellation or timeout terminates the worker and its descendants. On a
    timeout, remote temporary-file cleanup cannot be confirmed.

    :param profile: Name of the AiiDA profile loaded by the worker.
    :param identifier: UUID of the Computer or InstalledCode to test.
    :param kind: Selects the Computer or InstalledCode checks.
    :return: Diagnostic results, or a timed-out status.
    :raises ResourceDiagnosticsBusyError: If the per-process capacity is exhausted.
    :raises RuntimeError: If the worker exits unsuccessfully.
    """
    if not _slots.acquire(blocking=False):
        raise ResourceDiagnosticsBusyError('The resource diagnostic capacity is exhausted. Try again later.')
    try:
        with tempfile.TemporaryDirectory(prefix='aiida-computer-result-') as directory:
            result_path = Path(directory) / 'result.json'
            environment = os.environ.copy()
            environment['AIIDA_PATH'] = str(get_config().dirpath)
            process = await asyncio.create_subprocess_exec(
                sys.executable,
                '-m',
                'aiida_restapi.services.diagnostics',
                profile,
                identifier,
                kind,
                str(result_path),
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.DEVNULL,
                env=environment,
            )
            try:
                await asyncio.wait_for(process.wait(), timeout=TEST_TIMEOUT_SECONDS)
            except asyncio.TimeoutError:
                _terminate_tree(process.pid)
                await process.wait()
                if kind == 'computer':
                    return {'status': 'timed_out', 'checks': [], 'cleanup': 'unknown'}
                return {'status': 'timed_out'}
            except asyncio.CancelledError:
                _terminate_tree(process.pid)
                await process.wait()
                raise
            if process.returncode != 0:
                raise RuntimeError('Resource diagnostic worker failed.')
            return json.loads(result_path.read_text(encoding='utf-8'))
    finally:
        _slots.release()


def _run_worker() -> None:
    """Run one diagnostic in a subprocess and write the result for the API process."""
    profile, identifier, kind, result_path = sys.argv[1:]
    load_profile(profile)
    if kind == 'computer':
        computer = orm.Computer.collection.get(uuid=identifier)
        result = _computer_service.check_computer(computer, Path(result_path).parent)
    elif kind == 'code':
        code = orm.load_node(identifier)
        if not isinstance(code, orm.InstalledCode):
            raise InvalidRequestError('Only InstalledCodes can be tested.')
        result = code_service.check_installed_code(code)
    else:
        raise ValueError('Unknown diagnostic type.')
    Path(result_path).write_text(json.dumps(result), encoding='utf-8')


if __name__ == '__main__':
    _run_worker()
