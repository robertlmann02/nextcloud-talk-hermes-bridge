from http.server import BaseHTTPRequestHandler
import http.client
import json
import socket
import threading
import time
import unittest
from typing import cast
from nextcloud_talk_hermes_bridge.server import BoundedHTTPServer


class Handler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        pass

    def do_GET(self):
        cast(BoundedHTTPServer, self.server).mark_body_received(self.request)
        body = b"ok"
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


class BoundedServerTests(unittest.TestCase):
    def start(self, **kwargs):
        server = BoundedHTTPServer(("127.0.0.1", 0), Handler, **kwargs)
        thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02})
        thread.start()
        self.addCleanup(lambda: self.stop(server, thread))
        return server

    @staticmethod
    def stop(server, thread):
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)
        if thread.is_alive():
            raise AssertionError("HTTP serve thread leaked")
        if server._deadline_thread.is_alive():
            raise AssertionError("deadline thread leaked")

    def test_real_loopback_request_and_metadata_only_metrics(self):
        server = self.start(max_connections=2, read_timeout=1)
        connection = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=2)
        try:
            connection.request("GET", "/health")
            response = connection.getresponse()
            self.assertEqual(response.status, 200)
            self.assertEqual(response.read(), b"ok")
        finally:
            connection.close()
        metrics = server.metrics()
        self.assertEqual(metrics["accepted_connections"], 1)
        self.assertNotIn("127.0.0.1", str(metrics))

    def test_saturated_pool_returns_bounded_503_without_new_worker(self):
        server = self.start(max_connections=1, read_timeout=2)
        slow = socket.create_connection(("127.0.0.1", server.server_port), timeout=2)
        self.addCleanup(slow.close)
        slow.sendall(b"G")
        deadline = time.monotonic() + 1
        while server.metrics()["active_connections"] != 1 and time.monotonic() < deadline:
            time.sleep(0.01)
        connection = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=2)
        try:
            connection.request("GET", "/health")
            response = connection.getresponse()
            self.assertEqual(response.status, 503)
            self.assertEqual(json.loads(response.read()), {"error": "server_busy"})
        finally:
            connection.close()
        self.assertEqual(server.metrics()["rejected_connections"], 1)
        self.assertEqual(server.metrics()["active_connections"], 1)

    def test_absolute_deadline_terminates_slow_partial_request(self):
        server = self.start(max_connections=1, read_timeout=0.15)
        slow = socket.create_connection(("127.0.0.1", server.server_port), timeout=2)
        stopped = threading.Event()

        def trickle():
            while not stopped.wait(0.03):
                try:
                    slow.sendall(b"G")
                except OSError:
                    return

        feeder = threading.Thread(target=trickle)
        feeder.start()
        try:
            slow.sendall(b"G")
            try:
                self.assertEqual(slow.recv(1), b"")
            except ConnectionResetError:
                pass
        finally:
            stopped.set()
            feeder.join(timeout=1)
            slow.close()
        self.assertFalse(feeder.is_alive())
        self.assertEqual(server.metrics()["read_deadlines_expired"], 1)

    def test_configuration_is_bounded(self):
        for value in [0, 129, True]:
            with self.subTest(value=value), self.assertRaises(ValueError):
                BoundedHTTPServer(("127.0.0.1", 0), Handler, max_connections=value)


if __name__ == "__main__":
    unittest.main()
