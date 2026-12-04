"""Servidor HTTP mínimo del motor, solo con la biblioteca estándar.

Lo que necesita el motor y nada más: rutas con parámetros, respuestas JSON, archivos, eventos en vivo (SSE),
subida de archivos en el cuerpo crudo de un PUT y la protección de un servidor local:
  - Host: solo 127.0.0.1 / localhost (contra DNS rebinding).
  - Origin: solo la página publicada y localhost; CORS solo protege la lectura, así que los demás orígenes se
    rechazan antes de ejecutar nada.
  - Preflight con Private Network Access (Chrome pide permiso para que un sitio público hable con 127.0.0.1).
Cada petición se atiende en su hilo (ThreadingHTTPServer); los trabajos pesados van en la cola del pipeline.
"""
from __future__ import annotations

import json
import mimetypes
import re
import socket
import traceback
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Callable, Iterator
from urllib.parse import parse_qs, unquote, urlsplit

METHODS = "GET, POST, PUT, PATCH, DELETE, OPTIONS"
MAX_JSON = 1 << 20
CHUNK = 4 << 20


class HTTPError(Exception):
    def __init__(self, status: int, detail: str):
        super().__init__(detail)
        self.status = status
        self.detail = detail


@dataclass
class Response:
    body: bytes = b""
    status: int = 200
    content_type: str | None = "application/json"
    headers: dict = field(default_factory=dict)


@dataclass
class FileResponse:
    path: Path
    content_type: str | None = None


@dataclass
class EventStream:
    """Eventos del servidor (text/event-stream): cada texto que da el generador se envía apenas sale."""
    events: Iterator[str]


def json_response(data, status: int = 200) -> Response:
    return Response(json.dumps(data, ensure_ascii=False).encode(), status)


class Request:
    def __init__(self, handler: BaseHTTPRequestHandler, path: str, query: str):
        self.method = handler.command
        self.path = path
        self.headers = handler.headers
        self.query = {k: v[0] for k, v in parse_qs(query).items()}
        self._rfile = handler.rfile
        if handler.headers.get("Transfer-Encoding"):
            raise HTTPError(411, "Falta Content-Length")
        try:
            self.length = int(handler.headers.get("Content-Length") or 0)
        except ValueError:
            raise HTTPError(400, "Content-Length inválido")
        self.consumed = self.length == 0

    def body(self, limit: int = MAX_JSON) -> bytes:
        if self.length > limit:
            raise HTTPError(413, "El cuerpo es demasiado grande")
        self.consumed = True
        return self._rfile.read(self.length) if self.length else b""

    def json(self) -> dict:
        raw = self.body()
        if not raw:
            return {}
        try:
            data = json.loads(raw)
        except ValueError:
            raise HTTPError(400, "JSON inválido")
        if not isinstance(data, dict):
            raise HTTPError(400, "Se esperaba un objeto JSON")
        return data

    def save_to(self, fh) -> int:
        """Copia el cuerpo (un archivo subido) al archivo abierto, por partes."""
        left = self.length
        while left:
            buf = self._rfile.read(min(CHUNK, left))
            if not buf:
                raise HTTPError(400, "La subida se cortó")
            fh.write(buf)
            left -= len(buf)
        self.consumed = True
        return self.length


class App:
    def __init__(self, allowed_origin: str, allowed_hosts: set[str]):
        self.origin_rx = re.compile(allowed_origin)
        self.hosts = allowed_hosts
        self.routes: list[tuple[str, re.Pattern, Callable]] = []

    def route(self, method: str, pattern: str):
        """'/studies/{sid}/files/{rel:path}': {x} es un segmento; {x:path} toma el resto de la ruta."""
        rx = re.compile("^" + re.sub(r"\{(\w+)(:path)?\}",
                                     lambda m: f"(?P<{m[1]}>{'.+' if m[2] else '[^/]+'})", pattern) + "$")

        def deco(fn):
            self.routes.append((method, rx, fn))
            return fn

        return deco

    def get(self, p): return self.route("GET", p)
    def post(self, p): return self.route("POST", p)
    def put(self, p): return self.route("PUT", p)
    def patch(self, p): return self.route("PATCH", p)
    def delete(self, p): return self.route("DELETE", p)

    def match(self, method: str, path: str):
        allowed = False
        for m, rx, fn in self.routes:
            hit = rx.match(path)
            if hit:
                if m == method:
                    return fn, {k: unquote(v) for k, v in hit.groupdict().items()}
                allowed = True
        raise HTTPError(405 if allowed else 404, "Método no permitido" if allowed else "No encontrado")

    def server(self, host: str, port: int) -> ThreadingHTTPServer:
        app = self

        class Handler(_Handler):
            pass

        Handler.app = app
        cls = ThreadingHTTPServer
        if ":" in host:
            cls = type("Server6", (ThreadingHTTPServer,), {"address_family": socket.AF_INET6})
        srv = cls((host, port), Handler)
        srv.daemon_threads = True  # Ctrl+C no espera a las conexiones de eventos que quedan abiertas
        return srv


def _host_name(host: str) -> str:
    if host.startswith("["):
        return host[1:].split("]")[0]
    return host.rsplit(":", 1)[0] if host.count(":") == 1 else host


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "fmri-copilot"
    app: App

    def log_message(self, *args):  # sin una línea por petición en la ventana del motor
        pass

    def do_GET(self): self._handle()
    def do_POST(self): self._handle()
    def do_PUT(self): self._handle()
    def do_PATCH(self): self._handle()
    def do_DELETE(self): self._handle()
    def do_OPTIONS(self): self._handle()

    def _handle(self) -> None:
        app = self.app
        cors: dict = {}
        req: Request | None = None
        try:
            if _host_name(self.headers.get("Host") or "") not in app.hosts:
                raise HTTPError(400, "Host no permitido")
            origin = self.headers.get("Origin")
            if origin:
                if not app.origin_rx.match(origin):
                    raise HTTPError(403, "Origen no permitido")
                cors = {"Access-Control-Allow-Origin": origin, "Vary": "Origin"}
            url = urlsplit(self.path)
            if self.command == "OPTIONS":
                h = {**cors, "Access-Control-Allow-Methods": METHODS, "Access-Control-Max-Age": "600",
                     "Access-Control-Allow-Headers": self.headers.get("Access-Control-Request-Headers") or "*"}
                if self.headers.get("Access-Control-Request-Private-Network"):
                    h["Access-Control-Allow-Private-Network"] = "true"
                resp = Response(b"", 204, None, h)
            else:
                fn, params = app.match(self.command, url.path)
                req = Request(self, url.path, url.query)
                out = fn(req, **params)
                resp = out if isinstance(out, (Response, FileResponse, EventStream)) else json_response(out)
        except HTTPError as exc:
            resp = json_response({"detail": exc.detail}, exc.status)
        except Exception as exc:  # noqa: BLE001 — se informa y el servidor sigue
            traceback.print_exc()
            resp = json_response({"detail": f"Error interno del motor: {exc}"}, 500)
        if req is None or not req.consumed:
            self.close_connection = True  # quedó cuerpo sin leer: no se puede reusar la conexión
        try:
            self._send(resp, cors)
        except (BrokenPipeError, ConnectionResetError):
            self.close_connection = True

    def _head(self, status: int, headers: dict) -> None:
        self.send_response(status)
        for k, v in headers.items():
            self.send_header(k, v)
        if self.close_connection:
            self.send_header("Connection", "close")
        self.end_headers()

    def _send(self, resp, cors: dict) -> None:
        if isinstance(resp, EventStream):
            self.close_connection = True
            self._head(200, {**cors, "Content-Type": "text/event-stream; charset=utf-8", "Cache-Control": "no-cache"})
            try:
                for chunk in resp.events:
                    self.wfile.write(chunk.encode())
                    self.wfile.flush()
            except OSError:
                pass  # la página se cerró
            finally:
                close = getattr(resp.events, "close", None)
                if close:
                    close()
            return
        if isinstance(resp, FileResponse):
            p = resp.path
            ctype = resp.content_type or mimetypes.guess_type(p.name)[0] or "application/octet-stream"
            if ctype.startswith("text/"):
                ctype += "; charset=utf-8"
            size = p.stat().st_size
            self._head(200, {**cors, "Content-Type": ctype, "Content-Length": str(size), "Cache-Control": "no-cache"})
            if self.command != "HEAD":
                with open(p, "rb") as fh:
                    while buf := fh.read(CHUNK):
                        self.wfile.write(buf)
            return
        h = {**cors, **resp.headers, "Content-Length": str(len(resp.body))}
        if resp.content_type:
            h["Content-Type"] = resp.content_type
        self._head(resp.status, h)
        self.wfile.write(resp.body)
