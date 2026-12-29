"""A stand-in scanner for tests: its file store, served over anonymous FTP.

It models only what Lumen360 relies on, not the real scanner's behaviour.
"""
from __future__ import annotations

import socket
import threading


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class FakeScanner:
    def __init__(self, root: str):
        self.root = root                    # folder served over FTP
        self.ftp_port = None
        self._ftp = None

    def start(self) -> "FakeScanner":
        from pyftpdlib.authorizers import DummyAuthorizer
        from pyftpdlib.handlers import FTPHandler
        from pyftpdlib.servers import ThreadedFTPServer
        authorizer = DummyAuthorizer()
        authorizer.add_anonymous(self.root)
        handler = type("Handler", (FTPHandler,), {"authorizer": authorizer, "banner": "fake"})
        self.ftp_port = free_port()
        self._ftp = ThreadedFTPServer(("127.0.0.1", self.ftp_port), handler)
        threading.Thread(target=self._serve, daemon=True).start()
        return self

    def _serve(self):
        try:
            self._ftp.serve_forever(handle_exit=False)
        except OSError:
            pass                            # closed from stop()

    def stop(self):
        if self._ftp:
            self._ftp.close_all()

    def __enter__(self):
        return self.start()

    def __exit__(self, *exc):
        self.stop()
