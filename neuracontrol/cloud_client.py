"""HTTP client for the NeuraControl machine API. Never raises: every call returns (status, text); status None = no answer.

https only (the certificate is checked), redirects are NOT followed (a redirect would carry the key somewhere else), hard timeouts.
The API key is only put in the Authorization header; it is never logged and never part of an error text.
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

    def _post(self, path, payload):
        url = self.settings.base_url() + path
        if not (url.startswith("https://") or (self.allow_http and url.startswith("http://"))):
            return None, "URL must be https"
        body = json.dumps(payload).encode("utf-8")
        request = urllib.request.Request(url, data=body, method="POST", headers={
            "Content-Type": "application/json", "Authorization": "Bearer " + self.settings.api_key, "User-Agent": "gsn-v21-grader"})
        try:
            with self._opener.open(request, timeout=self.timeout) as response:
                return response.status, response.read(2000).decode("utf-8", "replace")
        except urllib.error.HTTPError as exc:                       # 4xx / 5xx (and refused redirects 3xx)
            try:
                text = exc.read(2000).decode("utf-8", "replace")
            except Exception:
                text = ""
            return exc.code, text
        except Exception as exc:                                    # no network, DNS, timeout, certificate
            return None, type(exc).__name__ + ": " + str(getattr(exc, "reason", exc))[:120].replace(self.settings.api_key, "***")

    def heartbeat(self, payload):
        return self._post("/api/v1/heartbeat", payload)

    def telemetry(self, payload):
        return self._post("/api/v1/telemetry", payload)
