"""Local HTTP + SSE host for the live panel (#117 phase 2; spec safety F).

- Binds **127.0.0.1 only**, on a random port.
- ``/events`` needs the unguessable token from the URL ``open_panel`` returns.
- Every request's ``Host`` header must be ``127.0.0.1:<port>`` or
  ``localhost:<port>``, which blocks other web pages and DNS rebinding.
- **GET only.** No endpoint changes the console or the server: the panel reads.
- Strict headers: ``Content-Security-Policy: default-src 'self'``,
  ``Referrer-Policy: no-referrer`` (the token is in the URL), ``nosniff``.
- A client that stops reading is dropped by the hub, never blocking it.

Standard library only (``http.server``), no new dependencies.
"""

from __future__ import annotations

import contextlib
import json
import logging
import secrets
import threading
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib import resources
from typing import Final
from urllib.parse import parse_qs, urlsplit

from rodecaster_mcp.panel.hub import EventHub

log = logging.getLogger(__name__)

KEEPALIVE_S: Final = 15.0
STATIC: Final = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/index.html": ("index.html", "text/html; charset=utf-8"),
    "/panel.js": ("panel.js", "text/javascript; charset=utf-8"),
    "/panel.css": ("panel.css", "text/css; charset=utf-8"),
}
HEADERS: Final = {
    "Content-Security-Policy": "default-src 'self'",
    "Referrer-Policy": "no-referrer",
    "X-Content-Type-Options": "nosniff",
    "Cache-Control": "no-store",
}


def _static(name: str) -> bytes | None:
    try:
        return resources.files("rodecaster_mcp.panel").joinpath("static", name).read_bytes()
    except (FileNotFoundError, OSError):
        return None


class _QuietServer(ThreadingHTTPServer):
    daemon_threads = True

    def handle_error(self, request: object, client_address: object) -> None:
        # A browser tab closing mid-stream is normal; keep it out of stderr.
        log.debug("panel client %s went away", client_address, exc_info=True)


class PanelHost:
    def __init__(self, hub: EventHub, *, keepalive_s: float = KEEPALIVE_S) -> None:
        self.hub = hub
        self.token = secrets.token_urlsafe(32)
        self.keepalive_s = keepalive_s
        self._stopping = threading.Event()
        self._server: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None

    @property
    def port(self) -> int:
        assert self._server is not None, "not started"
        return int(self._server.server_address[1])

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}/?token={self.token}"

    @property
    def running(self) -> bool:
        return self._server is not None

    def start(self) -> None:
        if self._server is not None:
            return
        self._stopping.clear()
        server = _QuietServer(("127.0.0.1", 0), _handler(self))
        self._server = server
        self._thread = threading.Thread(
            target=server.serve_forever, name="rodecaster-panel", daemon=True
        )
        self._thread.start()
        log.info("panel at http://127.0.0.1:%d/", self.port)

    def stop(self) -> None:
        self._stopping.set()
        if self._server is not None:
            self._server.shutdown()
            self._server.server_close()
            self._server = None

    def allowed_host(self, value: str | None) -> bool:
        return value in (f"127.0.0.1:{self.port}", f"localhost:{self.port}")


def _handler(host: PanelHost) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        server_version = "rodecaster-panel"
        sys_version = ""

        def log_message(self, format: str, *args: object) -> None:
            log.debug("panel: %s", format % args)

        def _send(self, status: HTTPStatus, body: bytes = b"", ctype: str = "text/plain") -> None:
            self.send_response(status)
            for key, value in HEADERS.items():
                self.send_header(key, value)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            if body and self.command != "HEAD":
                self.wfile.write(body)

        def _refuse_write(self) -> None:
            self.close_connection = True
            self._send(HTTPStatus.METHOD_NOT_ALLOWED, b"the panel is read-only\n")

        do_POST = do_PUT = do_PATCH = do_DELETE = _refuse_write

        def do_GET(self) -> None:
            if not host.allowed_host(self.headers.get("Host")):
                self.close_connection = True
                self._send(HTTPStatus.MISDIRECTED_REQUEST, b"wrong host\n")
                return
            parts = urlsplit(self.path)
            if parts.path == "/events":
                token = parse_qs(parts.query).get("token", [""])[0]
                if not secrets.compare_digest(token.encode(), host.token.encode()):
                    self.close_connection = True
                    self._send(HTTPStatus.FORBIDDEN, b"bad token\n")
                    return
                self._stream()
                return
            entry = STATIC.get(parts.path)
            body = _static(entry[0]) if entry else None
            if entry is None or body is None:
                self._send(HTTPStatus.NOT_FOUND, b"not found\n")
                return
            self._send(HTTPStatus.OK, body, entry[1])

        def _stream(self) -> None:
            self.close_connection = True
            self.send_response(HTTPStatus.OK)
            for key, value in HEADERS.items():
                self.send_header(key, value)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Connection", "close")
            # Chunked, so browsers deliver each event as it arrives (curl doesn't care,
            # but Chrome held a read-until-close body back).
            self.send_header("Transfer-Encoding", "chunked")
            self.end_headers()
            sub = host.hub.subscribe()
            quiet = 0.0
            try:
                while not host._stopping.is_set() and not sub.dropped.is_set():
                    event = sub.get(timeout=0.5)  # short, so stop() is noticed quickly
                    if event is None:
                        quiet += 0.5
                        if quiet < host.keepalive_s:
                            continue
                        quiet = 0.0
                        self._chunk(b": keepalive\n\n")
                    else:
                        quiet = 0.0
                        data = json.dumps(event, ensure_ascii=False)
                        self._chunk(f"data: {data}\n\n".encode())
            except (BrokenPipeError, ConnectionResetError, OSError):
                pass
            finally:
                host.hub.unsubscribe(sub)
                with contextlib.suppress(OSError):
                    self.wfile.write(b"0\r\n\r\n")

        def _chunk(self, data: bytes) -> None:
            self.wfile.write(f"{len(data):X}\r\n".encode() + data + b"\r\n")
            self.wfile.flush()

    return Handler
