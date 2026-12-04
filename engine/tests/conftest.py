import gzip
import struct
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def write_nifti(path: Path, shape, pixdim=(2.0, 2.0, 2.0, 2.0)):
    """NIfTI-1 mínimo (cabecera + algo de datos) para probar la detección."""
    dim = [len(shape)] + list(shape) + [1] * (7 - len(shape))
    hdr = bytearray(352)
    struct.pack_into("<i", hdr, 0, 348)
    struct.pack_into("<8h", hdr, 40, *dim)
    struct.pack_into("<h", hdr, 70, 16)  # float32
    struct.pack_into("<h", hdr, 72, 32)
    struct.pack_into("<8f", hdr, 76, 1.0, *pixdim, 0, 0, 0)
    struct.pack_into("<f", hdr, 108, 352.0)
    struct.pack_into("<B", hdr, 123, 2 | 8)  # mm, s
    hdr[344:348] = b"n+1\0"
    data = bytes(hdr) + bytes(4000)
    opener = gzip.open if str(path).endswith(".gz") else open
    with opener(path, "wb") as fh:
        fh.write(data)
    return path


@pytest.fixture
def mk_nifti():
    return write_nifti


@pytest.fixture
def data_dir(tmp_path, monkeypatch):
    from app.config import settings

    monkeypatch.setattr(settings, "data_dir", tmp_path / "estudios")
    settings.data_dir.mkdir()
    return settings.data_dir


class _Resp:
    def __init__(self, status: int, headers, body: bytes):
        self.status_code = status
        self.headers = {k.lower(): v for k, v in headers}
        self.text = body.decode("utf-8", "replace")

    def json(self):
        import json

        return json.loads(self.text)


class Client:
    """Cliente HTTP de prueba contra el motor real (servidor en un puerto libre)."""

    def __init__(self, port: int):
        self.port = port

    def request(self, method: str, path: str, json=None, data: bytes | None = None, headers: dict | None = None):
        import http.client
        import json as _json

        h = dict(headers or {})
        body = data
        if json is not None:
            body = _json.dumps(json).encode()
            h.setdefault("Content-Type", "application/json")
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        try:
            conn.request(method, path, body=body, headers=h)
            r = conn.getresponse()
            return _Resp(r.status, r.getheaders(), r.read())
        finally:
            conn.close()

    def get(self, path, **kw): return self.request("GET", path, **kw)
    def post(self, path, **kw): return self.request("POST", path, **kw)
    def put(self, path, **kw): return self.request("PUT", path, **kw)
    def patch(self, path, **kw): return self.request("PATCH", path, **kw)
    def delete(self, path, **kw): return self.request("DELETE", path, **kw)
    def options(self, path, **kw): return self.request("OPTIONS", path, **kw)


@pytest.fixture
def api(monkeypatch, data_dir):
    import threading

    from app import main

    monkeypatch.setattr(main, "_tools", lambda: {"feat": True})
    srv = main.app.server("127.0.0.1", 0)
    threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()
    yield Client(srv.server_address[1])
    srv.shutdown()
    srv.server_close()
