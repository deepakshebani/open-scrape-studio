"""An app on this PC that a connection can talk to, and that says what the test wants."""
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from studio.connect import webhook as W


class Server:
    """An app on this PC. `says` holds its next answers: a status, (status, body) or (status, body, headers); after them it says 200."""

    def __init__(self):
        self.got, self.says, me = [], [], self

        class H(BaseHTTPRequestHandler):
            def answer(self):
                raw = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                me.got.append({"method": self.command, "path": self.path, "headers": dict(self.headers), "raw": raw, "body": json.loads(raw) if raw else None})
                x = me.says.pop(0) if me.says else me.default(me.got[-1])
                x = x if isinstance(x, tuple) else (x,)
                status, body, heads = x + (b"", {})[len(x) - 1:]
                body = body if isinstance(body, bytes) else json.dumps(body).encode()
                self.send_response(status)
                for k, v in {"Content-Length": str(len(body)), **heads}.items():
                    self.send_header(k, v)
                self.end_headers()
                self.wfile.write(body)

            do_GET = do_POST = do_PUT = answer

            def log_message(self, *a):
                pass

        self.default = lambda r: (200, {})
        self.http = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.http.server_address[1]}"
        threading.Thread(target=self.http.serve_forever, daemon=True).start()


@pytest.fixture
def app(monkeypatch):
    s = Server()
    monkeypatch.setattr(W, "_sleep", lambda n: s.waits.append(n))
    s.waits = []
    yield s
    s.http.shutdown()
    s.http.server_close()
