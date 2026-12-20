"""A small fake of the NeuraControl machine API for tests (http, local). `python3 tools/fake_neuracontrol_server.py [port]`.
Checks the Bearer key, refuses a repeated event_id with 409, counts what it stored. Used by tests/test_neuracontrol_client.py."""
import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class FakeServer:
    def __init__(self, key="testkey", machine="NC-TEST", port=0, anon=None):
        """anon set = behave like Supabase with 006_machine_connector.sql: /rest/v1/rpc/nc_machine_*, answer 200 + inner status."""
        self.key, self.machine, self.anon = key, machine, anon
        self.telemetry, self.heartbeats, self.event_ids = [], [], set()
        self.down, self.force_status, self.drop_answer = False, None, 0
        self.commands, self.acks, self.storage = [], [], []           # waiting remote commands (dicts) and the machine's answers     # drop_answer: store the record but answer 500 N times
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
                if outer.down:
                    return self.send_error(503)
                if outer.anon is not None:
                    return self._rpc(body)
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

            def _rpc(self, body):
                if self.headers.get("apikey") != outer.anon or self.headers.get("Authorization") != "Bearer " + outer.anon:
                    return self._send(401, {"message": "Invalid API key"})          # PostgREST: wrong public key
                name = self.path.rsplit("/", 1)[-1]
                if not self.path.startswith("/rest/v1/rpc/") or name not in (
                        "nc_machine_heartbeat", "nc_machine_telemetry", "nc_machine_poll_commands", "nc_machine_ack_command",
                        "nc_machine_storage"):
                    return self._send(404, {"message": "function not found"})
                key, payload = body.get("p_api_key"), body.get("p_payload") or {}
                if key != outer.key:
                    return self._send(200, {"ok": False, "status": 401})
                if name == "nc_machine_poll_commands":
                    if body.get("p_machine_id") != outer.machine:
                        return self._send(200, {"ok": False, "status": 403})
                    out, outer.commands = outer.commands[:1], outer.commands[1:]
                    return self._send(200, {"ok": True, "status": 200, "commands": out})
                if name == "nc_machine_storage":
                    if payload.get("machine_id") != outer.machine:
                        return self._send(200, {"ok": False, "status": 403})
                    outer.storage.append(payload)
                    return self._send(200, {"ok": True, "status": 200})
                if name == "nc_machine_ack_command":
                    outer.acks.append((body.get("p_command_id"), body.get("p_status"), body.get("p_message")))
                    return self._send(200, {"ok": True, "status": 200})
                if payload.get("machine_id") != outer.machine:
                    return self._send(200, {"ok": False, "status": 403})
                if outer.force_status:
                    return self._send(200, {"ok": False, "status": outer.force_status})
                if name == "nc_machine_heartbeat":
                    outer.heartbeats.append(payload)
                    return self._send(200, {"ok": True, "status": 200})
                if payload["event_id"] in outer.event_ids:
                    return self._send(200, {"ok": False, "status": 409, "code": "DUPLICATE_EVENT_ID"})
                outer.event_ids.add(payload["event_id"])
                outer.telemetry.append(payload)
                if outer.drop_answer > 0:
                    outer.drop_answer -= 1
                    return self.send_error(500)
                return self._send(200, {"ok": True, "status": 201})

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
