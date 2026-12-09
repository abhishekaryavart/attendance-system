"""Run the Step 7I API assertions over a real loopback HTTP server.

Usage: run this file with the backend virtual environment Python. The existing
pytest fixtures create and remove the local scratch database and storage.
"""
from __future__ import annotations

import collections
import json
import sys
import threading
import urllib.error
import urllib.request
import uuid
from pathlib import Path

import pytest
from werkzeug.serving import make_server

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
COUNTS = collections.Counter()


class Response:
    def __init__(self, response):
        self.status_code = response.status
        self.headers = response.headers
        self.data = response.read()

    def get_json(self):
        return json.loads(self.data)


class HttpClient:
    def request(self, method, path, headers=None, json=None, data=None, content_type=None):
        headers = dict(headers or {})
        body = None
        if json is not None:
            body = __import__("json").dumps(json).encode()
            headers["Content-Type"] = "application/json"
        elif data is not None:
            boundary = "step7i-" + uuid.uuid4().hex
            parts = []
            for name, value in data.items():
                parts.append(f"--{boundary}\r\n".encode())
                if isinstance(value, tuple):
                    stream, filename = value[:2]
                    parts.append(f'Content-Disposition: form-data; name="{name}"; filename="{filename}"\r\nContent-Type: application/octet-stream\r\n\r\n'.encode())
                    parts.append(stream.read())
                else:
                    parts.append(f'Content-Disposition: form-data; name="{name}"\r\n\r\n{value}'.encode())
                parts.append(b"\r\n")
            parts.append(f"--{boundary}--\r\n".encode())
            body = b"".join(parts)
            headers["Content-Type"] = f"multipart/form-data; boundary={boundary}"
        req = urllib.request.Request("http://127.0.0.1:5001" + path, data=body, headers=headers, method=method)
        try:
            raw = urllib.request.urlopen(req, timeout=30)
        except urllib.error.HTTPError as exc:
            raw = exc
        with raw:
            result = Response(raw)
        COUNTS[result.status_code] += 1
        return result

    def get(self, path, **kw): return self.request("GET", path, **kw)
    def post(self, path, **kw): return self.request("POST", path, **kw)
    def put(self, path, **kw): return self.request("PUT", path, **kw)
    def patch(self, path, **kw): return self.request("PATCH", path, **kw)


@pytest.fixture(autouse=True)
def live_http(monkeypatch, request):
    module = request.module
    original_create = module.create_app
    servers = []

    def create_live(*args, **kwargs):
        app = original_create(*args, **kwargs)
        server = make_server("127.0.0.1", 5001, app, threaded=True)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        servers.append((server, thread))
        app.test_client = HttpClient
        return app

    monkeypatch.setattr(module, "create_app", create_live)
    yield
    for server, thread in servers:
        server.shutdown()
        thread.join(timeout=10)
        server.server_close()


if __name__ == "__main__":
    result = pytest.main([
        str(ROOT / "tests" / "test_step7i_comprehensive_profile.py"), "-q",
        str(ROOT / "tests" / "test_step7_enrollments_import_promotion.py") + "::test_promotion_option_a_closed_session_rollover_and_terminal_graduation",
        "--basetemp=" + str(ROOT / "step7i_http_tmp"), "-p", "no:cacheprovider",
    ], plugins=[sys.modules[__name__]])
    print("HTTP_STATUS_COUNTS=" + json.dumps(dict(sorted(COUNTS.items()))))
    raise SystemExit(result)
