# Extra part of tools/ui_selftest.py: NeuraControl card + lamp against a FAKE local server (never the real site, never the owner's key).
import sys
sys.path.insert(0, str(ROOT / "tools"))
from datetime import datetime
from fake_neuracontrol_server import FakeServer
import neuracontrol.cloud_client as _cc
import neuracontrol.worker as _w

server = FakeServer(key="selftestkey", machine="NC-SELFTEST")
ctl = app.cloud
app._ask_admin_password = lambda title: True
_orig_client = _cc.CloudClient
app._switch_page("Network")
pump(0.5)
print("== cloud: lamp before:", ctl.lamp(), "| enabled:", ctl.settings.enabled)
app.nc_url_var.set("https://example.invalid")
print("  save with a bad key field:", repr(ctl.save("http://insecure", "NC-SELFTEST", "selftestkey")))
print("  save ok:", repr(ctl.save("https://localhost", "NC-SELFTEST", "selftestkey")))
import neuracontrol_ui as _ui
class _HttpClient(_orig_client):                      # the fake server speaks http; only this test does that
    def __init__(self, settings, **kw):
        super().__init__(settings, allow_http=True, timeout=2)
_ui.CloudClient = _HttpClient
print("  enable:", repr(ctl.set_enabled(True)), "| listener attached:", ctl.collector.on_row in app.processing_thread.cashew_log.listeners)
ctl.settings.url = server.url
ctl.worker.settings.interval_s = 3
ctl.worker._next_interval = 0
for n in range(4):
    app.processing_thread.cashew_log.write({"id": n, "result": "GOOD", "grade": "W240"})
app.processing_thread.cashew_log.write({"id": 9, "result": "UNDEFINED"})
pump(4.0)
print("  server got: heartbeats", len(server.heartbeats), "| telemetry", len(server.telemetry), "|",
      [(t["good_count"], t["undefined_count"], t["grade_counts"]) for t in server.telemetry][:2])
print("  lamp:", ctl.lamp(), "| status:", ctl.worker.status()["state"])
shot(app, "31_network_cloud")
server.down = True
pump(1.0)
app.processing_thread.cashew_log.write({"id": 10, "result": "GOOD", "grade": "W240"})
pump(70.0 if False else 8.0)
print("  server down: pending", ctl.worker.status()["pending"], "| error:", ctl.worker.status()["error"][:40])
server.down = False
ctl.worker._retry_at = 0
pump(4.0)
print("  server back: pending", ctl.worker.status()["pending"], "| telemetry rows", len(server.telemetry))
print("  disable:", repr(ctl.set_enabled(False)), "| lamp:", ctl.lamp())
server.stop()
