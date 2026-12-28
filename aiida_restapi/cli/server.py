"""Lifecycle management for the standalone REST API server."""

import os
import sys

import uvicorn


class RestartController:
    """Coordinate one restart request with the CLI-owned Uvicorn server."""

    def __init__(self, server: uvicorn.Server) -> None:
        """Bind the controller to the server it will shut down.

        :param server: The Uvicorn server owned by the CLI.
        :type server: uvicorn.Server
        """
        self.server = server
        self.pending = False

    async def shutdown(self) -> None:
        """Mark the restart pending and request a graceful server shutdown.

        The caller must invoke this after sending the restart response.
        """
        self.pending = True
        self.server.should_exit = True


def run_server(*, root_path: str, host: str, port: int, watch: bool) -> None:
    """Run the CLI-owned server until shutdown.

    A restart replaces the interpreter after graceful shutdown. Watch mode and
    multiple workers instead use Uvicorn's supervisor and do not support this
    restart mechanism.

    :param root_path: External URL path prefix for the API.
    :type root_path: str
    :param host: Address on which to serve the API.
    :type host: str
    :param port: Port on which to serve the API; zero requests an available port.
    :type port: int
    :param watch: Whether Uvicorn should reload when source files change.
    :type watch: bool
    :raises ValueError: If ``WEB_CONCURRENCY`` is not an integer.
    :raises OSError: If replacing the interpreter fails.
    :raises SystemExit: If the single-worker server fails to start.
    """
    workers = int(os.environ.get('WEB_CONCURRENCY', '1'))
    if watch or workers > 1:
        uvicorn.run(
            'aiida_restapi.main:create_app',
            root_path=root_path,
            host=host,
            port=port,
            reload=watch,
            reload_dirs=['aiida_restapi'],
            factory=True,
        )
        return

    from aiida_restapi.main import create_app

    app = create_app()
    config = uvicorn.Config(app, root_path=root_path, host=host, port=port)
    server = uvicorn.Server(config)
    controller = RestartController(server)
    app.state.restart_controller = controller

    try:
        server.run()
    except KeyboardInterrupt:
        return

    if controller.pending:
        os.execv(sys.executable, sys.orig_argv)
    if not server.started:
        raise SystemExit(3)
