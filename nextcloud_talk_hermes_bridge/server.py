"""Bounded HTTP admission and absolute request-read deadlines.

Request parsing threads never run Hermes jobs. Completed request bodies must call
``mark_body_received`` before handing work to the durable queue or a bounded API
client. The single deadline thread sleeps until a real deadline; it does not poll
while idle. This module does not authenticate application endpoints.
"""
from __future__ import annotations

from http.server import ThreadingHTTPServer
import socket
import sys
import threading
import time
from typing import TYPE_CHECKING
if TYPE_CHECKING:
    from .runtime import BridgeRuntime
    from .security import RateLimiter


class BoundedHTTPServer(ThreadingHTTPServer):
    runtime: "BridgeRuntime | None" = None
    rate_limiter: "RateLimiter | None" = None
    daemon_threads = False
    block_on_close = True
    allow_reuse_address = True

    def __init__(self, address, handler, *, max_connections: int = 16, read_timeout: float = 15.0):
        if type(max_connections) is not int or not 1 <= max_connections <= 128:
            raise ValueError("max_connections must be between 1 and 128")
        if not 0 < read_timeout <= 300:
            raise ValueError("read_timeout must be positive and bounded")
        self.request_queue_size = max_connections
        self._slots = threading.BoundedSemaphore(max_connections)
        self._condition = threading.Condition()
        self._deadlines: dict[socket.socket, float] = {}
        self._active = 0
        self._accepted = 0
        self._rejected = 0
        self._expired = 0
        self._handler_errors = 0
        self._client_disconnects = 0
        self._closing = False
        self._read_timeout = float(read_timeout)
        super().__init__(address, handler)
        self._deadline_thread = threading.Thread(
            target=self._deadline_loop, name="bridge-http-read-deadlines", daemon=True
        )
        self._deadline_thread.start()

    def process_request(self, request, client_address):
        if not isinstance(request, socket.socket):
            raise TypeError("TCP socket required")
        if not self._slots.acquire(blocking=False):
            with self._condition:
                self._rejected += 1
            try:
                request.settimeout(1.0)
                body = b'{"error":"server_busy"}'
                request.sendall(
                    b"HTTP/1.1 503 Service Unavailable\r\nConnection: close\r\n"
                    b"Retry-After: 2\r\nContent-Type: application/json\r\n"
                    + b"Content-Length: " + str(len(body)).encode("ascii") + b"\r\n\r\n" + body
                )
            except OSError:
                pass
            finally:
                self.shutdown_request(request)
            return
        request.settimeout(self._read_timeout)
        with self._condition:
            self._active += 1
            self._accepted += 1
            self._deadlines[request] = time.monotonic() + self._read_timeout
            self._condition.notify_all()
        try:
            super().process_request(request, client_address)
        except BaseException:
            self._release(request)
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self._release(request)

    def _release(self, request):
        with self._condition:
            self._deadlines.pop(request, None)
            self._active -= 1
            self._condition.notify_all()
        self._slots.release()

    def mark_body_received(self, request: socket.socket) -> None:
        """Stop the read watchdog once a bounded body is fully consumed."""
        with self._condition:
            self._deadlines.pop(request, None)
            self._condition.notify_all()

    def _deadline_loop(self):
        while True:
            with self._condition:
                if self._closing:
                    return
                if not self._deadlines:
                    self._condition.wait()
                    continue
                delay = min(self._deadlines.values()) - time.monotonic()
                if delay > 0:
                    self._condition.wait(delay)
                    continue
                now = time.monotonic()
                expired = [request for request, deadline in self._deadlines.items() if deadline <= now]
                for request in expired:
                    self._deadlines.pop(request, None)
                self._expired += len(expired)
            for request in expired:
                self.shutdown_request(request)

    def metrics(self) -> dict[str, int]:
        with self._condition:
            return {"active_connections": self._active, "accepted_connections": self._accepted,
                    "rejected_connections": self._rejected, "read_deadlines_expired": self._expired,
                    "handler_errors": self._handler_errors, "client_disconnects": self._client_disconnects}

    def handle_error(self, request, client_address):
        # socketserver's default dumps a traceback and client address. Count
        # failures without leaking paths, identifiers or exception payloads.
        error = sys.exc_info()[1]
        with self._condition:
            if isinstance(error, (BrokenPipeError, ConnectionResetError, TimeoutError)):
                self._client_disconnects += 1
            else:
                self._handler_errors += 1

    def server_close(self):
        with self._condition:
            self._closing = True
            pending = list(self._deadlines)
            self._deadlines.clear()
            self._condition.notify_all()
        for request in pending:
            self.shutdown_request(request)
        super().server_close()
        if hasattr(self, "_deadline_thread") and self._deadline_thread is not threading.current_thread():
            self._deadline_thread.join(timeout=2)
