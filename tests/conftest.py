import json
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
import uvicorn

from project_brain.server.app import create_app
from project_brain.server.store import Store


class BrainServer:
    """A real server that a test can stop and start again."""

    def __init__(self, db_path):
        self.db_path = db_path
        self.setup_key = "setup-key-for-tests-only"
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            self.port = s.getsockname()[1]
        self.url = f"http://127.0.0.1:{self.port}"
        self._server = None

    def start(self):
        app = create_app(self.db_path, self.setup_key, rate_limit=0)
        config = uvicorn.Config(
            app, host="127.0.0.1", port=self.port, log_level="error", timeout_graceful_shutdown=1
        )
        self._server = uvicorn.Server(config)
        self._thread = threading.Thread(target=self._server.run)
        self._thread.start()
        while not self._server.started:
            time.sleep(0.01)

    def stop(self):
        if self._server:
            self._server.should_exit = True
            self._thread.join()
            self._server = None

    def database(self):
        """Direct access, for setting up and checking."""
        return Store(self.db_path)


@pytest.fixture
def brain(tmp_path):
    folder = tmp_path / "server"
    folder.mkdir()
    server = BrainServer(folder / "brain.db")
    server.start()
    yield server
    server.stop()


@pytest.fixture
def stub():
    """A pretend server for replies a real one can't be made to give."""
    servers = []

    def start(answer):
        """answer(method, path, body) returns (status, body, seconds to wait)."""

        class Handler(BaseHTTPRequestHandler):
            def reply(self):
                sent = self.rfile.read(int(self.headers.get("Content-Length", 0)))
                status, body, wait = answer(self.command, self.path, sent)
                time.sleep(wait)
                data = body.encode() if isinstance(body, str) else json.dumps(body).encode()
                try:
                    self.send_response(status)
                    self.send_header("Content-Length", str(len(data)))
                    self.end_headers()
                    self.wfile.write(data)
                except OSError:
                    pass  # the client gave up waiting

            do_GET = do_POST = reply

            def log_message(self, *args):
                pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        server.daemon_threads = True
        threading.Thread(target=server.serve_forever, daemon=True).start()
        servers.append(server)
        return f"http://127.0.0.1:{server.server_port}"

    yield start
    for server in servers:
        server.shutdown()
        server.server_close()
