"""A small fake of the NeuraControl machine API for tests (http, local). `python3 tools/fake_neuracontrol_server.py [port]`.
Checks the Bearer key, refuses a repeated event_id with 409, counts what it stored. Used by tests/test_neuracontrol_client.py."""
import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class FakeServer:
    def __init__(self, key="testkey", machine="NC-TEST", port=0):
        self.key, self.machine = key, machine
        self.telemetry, self.heartbeats, self.event_ids = [], [], set()
        self.down, self.force_status, self.drop_answer = False, None, 0     # drop_answer: store the record but answer 500 N times
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
                if outer.down:
                    return self.send_error(503)
                if self.headers.get("Authorization") != "Bearer " + outer.key:
                    return self._send(401, {"error": "bad key"})
                if body.get("machine_id") != outer.machine:
                    return self._send(403, {"error": "wrong machine"})
                if outer.force_status:
                    return self._send(outer.force_status, {"error": "forced"})
                if self.path == "/api/v1/heartbeat":
                    outer.heartbeats.append(body)
                    return self._send(200, {"ok": True})
                if self.path == "/api/v1/telemetry":
                    if body["event_id"] in outer.event_ids:
                        return self._send(409, {"code": "DUPLICATE_EVENT_ID"})
                    outer.event_ids.add(body["event_id"])
                    outer.telemetry.append(body)
                    if outer.drop_answer > 0:
                        outer.drop_answer -= 1
                        return self.send_error(500)
                    return self._send(201, {"ok": True})
                self._send(404, {})

            def _send(self, code, data):
                raw = json.dumps(data).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

        self.httpd = ThreadingHTTPServer(("127.0.0.1", port), Handler)
        self.port = self.httpd.server_address[1]
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()

    @property
    def url(self):
        return f"http://127.0.0.1:{self.port}"

    def stop(self):
        self.httpd.shutdown()
        self.httpd.server_close()


if __name__ == "__main__":
    s = FakeServer(port=int(sys.argv[1]) if len(sys.argv) > 1 else 8765)
    print("fake NeuraControl on", s.url, "key=testkey machine=NC-TEST")
    s.thread.join()
