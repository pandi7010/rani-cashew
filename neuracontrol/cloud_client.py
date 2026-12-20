"""HTTP client for the NeuraControl machine API. Never raises: every call returns (status, text); status None = no answer.

https only (the certificate is checked), redirects are NOT followed (a redirect would carry the key somewhere else), hard timeouts.
The API key is only put in the Authorization header; it is never logged and never part of an error text.

Two servers, same payloads and the same answers (status numbers) for the worker:
- the website: POST <url>/api/v1/heartbeat | telemetry, header `Authorization: Bearer <api key>`;
- Supabase (TCM Vision app, when `settings.anon_key` is set): POST <url>/rest/v1/rpc/nc_machine_heartbeat | nc_machine_telemetry with
  the public key in `apikey` / `Authorization` and {"p_api_key": <api key>, "p_payload": <payload>} as the body. The function answers
  HTTP 200 with {"status": 200 | 201 | 400 | 401 | 403 | 409, ...}; that inner status is returned, so 409 still means "already stored".
"""
import json
import logging
import ssl
import urllib.error
import urllib.request

log = logging.getLogger("neuracontrol")
TIMEOUT_S = 10


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


class CloudClient:
    def __init__(self, settings, allow_http=False, timeout=TIMEOUT_S):
        self.settings, self.allow_http, self.timeout = settings, allow_http, timeout
        handlers = [_NoRedirect()]
        if not allow_http:
            handlers.append(urllib.request.HTTPSHandler(context=ssl.create_default_context()))
        self._opener = urllib.request.build_opener(*handlers)

    def _post(self, path, payload, rpc=None):
        settings = self.settings
        if rpc and settings.uses_supabase():
            url = settings.base_url() + "/rest/v1/rpc/" + rpc
            body = json.dumps({"p_api_key": settings.api_key, "p_payload": payload}).encode("utf-8")
            headers = {"Content-Type": "application/json", "apikey": settings.anon_key, "Authorization": "Bearer " + settings.anon_key,
                       "User-Agent": "gsn-v21-grader"}
        else:
            url = settings.base_url() + path
            body = json.dumps(payload).encode("utf-8")
            headers = {"Content-Type": "application/json", "Authorization": "Bearer " + settings.api_key, "User-Agent": "gsn-v21-grader"}
            rpc = None
        if not (url.startswith("https://") or (self.allow_http and url.startswith("http://"))):
            return None, "URL must be https"
        request = urllib.request.Request(url, data=body, method="POST", headers=headers)
        try:
            with self._opener.open(request, timeout=self.timeout) as response:
                text = response.read(4000).decode("utf-8", "replace")
                return (self._inner_status(response.status, text) if rpc else response.status), text
        except urllib.error.HTTPError as exc:                       # 4xx / 5xx (and refused redirects 3xx)
            try:
                text = exc.read(2000).decode("utf-8", "replace")
            except Exception:
                text = ""
            if rpc and exc.code == 404:
                text = "the Supabase functions are missing: run 006_machine_connector.sql. " + text
            return exc.code, text
        except Exception as exc:                                    # no network, DNS, timeout, certificate
            msg = type(exc).__name__ + ": " + str(getattr(exc, "reason", exc))[:120]
            for secret in (settings.api_key, settings.anon_key):
                if secret:
                    msg = msg.replace(secret, "***")
            return None, msg

    @staticmethod
    def _inner_status(http_status, text):
        """Supabase function answer -> the status inside it (an answer without one is a server problem: 502)."""
        try:
            inner = json.loads(text).get("status")
            return int(inner) if inner is not None else 502
        except (ValueError, AttributeError, TypeError):
            return 502

    # ------------------------------------------------------------------ remote Start / Stop (Supabase only)
    def _rpc(self, name, body):
        settings = self.settings
        if not settings.uses_supabase():
            return None, "remote commands need direct Supabase reporting"
        url = settings.base_url() + "/rest/v1/rpc/" + name
        if not (url.startswith("https://") or (self.allow_http and url.startswith("http://"))):
            return None, "URL must be https"
        request = urllib.request.Request(url, data=json.dumps(body).encode("utf-8"), method="POST", headers={
            "Content-Type": "application/json", "apikey": settings.anon_key, "Authorization": "Bearer " + settings.anon_key,
            "User-Agent": "gsn-v21-grader"})
        try:
            with self._opener.open(request, timeout=self.timeout) as response:
                text = response.read(8000).decode("utf-8", "replace")
                return self._inner_status(response.status, text), text
        except urllib.error.HTTPError as exc:
            return exc.code, ""
        except Exception as exc:
            return None, type(exc).__name__

    def poll_commands(self):
        """(status, text, [command dicts]). An empty list when nothing waits or on any error."""
        status, text = self._rpc("nc_machine_poll_commands", {"p_api_key": self.settings.api_key, "p_machine_id": self.settings.machine_id})
        commands = []
        if status == 200:
            try:
                commands = [c for c in json.loads(text).get("commands", []) if isinstance(c, dict)]
            except (ValueError, AttributeError):
                commands = []
        return status, ("" if status == 200 else text), commands

    def ack_command(self, command_id, status, message=""):
        return self._rpc("nc_machine_ack_command", {"p_api_key": self.settings.api_key, "p_command_id": command_id,
                                                    "p_status": status, "p_message": str(message or "")[:300]})

    def storage(self, payload):
        """Disk space and picture counts (Supabase only): (status, text)."""
        return self._rpc("nc_machine_storage", {"p_api_key": self.settings.api_key, "p_payload": payload})

    def heartbeat(self, payload):
        return self._post("/api/v1/heartbeat", payload, rpc="nc_machine_heartbeat")

    def telemetry(self, payload):
        return self._post("/api/v1/telemetry", payload, rpc="nc_machine_telemetry")
