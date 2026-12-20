"""Load the machine key file from the TCM Vision app into the grader's cloud settings, from a terminal.

    python3 tools/neuracontrol_import_key.py ~/Downloads/Rani_Cashew_Sorter-1_API_Key.json [--test] [--enable]

--test    send one heartbeat ("stopped") and say whether the server accepted the key
--enable  switch reporting on (the grader starts sending at its next start)
The same can be done in the grader: NETWORK page > NEURACONTROL > LOAD KEY FILE. The key is never printed.
Run it while the grader is closed, or use the button inside the grader instead.
"""
import argparse
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from neuracontrol import configuration as cfg          # noqa: E402
from neuracontrol import keyfile                       # noqa: E402
from neuracontrol.cloud_client import CloudClient      # noqa: E402
from neuracontrol.sysinfo import SysInfo               # noqa: E402


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("key_file")
    ap.add_argument("--test", action="store_true")
    ap.add_argument("--enable", action="store_true")
    ap.add_argument("--config", default=str(cfg.CONFIG_PATH))
    args = ap.parse_args(argv)
    try:
        settings = keyfile.apply(cfg.load(args.config), args.key_file)
    except keyfile.KeyFileError as exc:
        print("Not loaded:", exc)
        return 2
    if args.enable:
        settings.enabled = True
    cfg.save(settings, args.config)
    where = "TCM Vision (Supabase, direct)" if settings.uses_supabase() else "website"
    print(f"Saved {args.config}\n  machine  {settings.machine_id}  {settings.factory_name} {settings.machine_name}".rstrip())
    print(f"  target   {where}  {settings.url}\n  reporting {'ON' if settings.enabled else 'OFF (enable it on the NETWORK page)'}")
    if args.test:
        payload = {"machine_id": settings.machine_id, "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                   "operating_status": "stopped", "software_version": "connector-test", "ai_model_version": "", "fps": None}
        payload.update(SysInfo().snapshot())
        status, text = CloudClient(settings).heartbeat(payload)
        if status is not None and 200 <= status < 300:
            print("Test: OK, the server accepted the key. The app now shows this machine as Stopped (online).")
            return 0
        reason = "the key or machine ID was refused" if status in (401, 403) else (f"server answered {status}" if status else "no connection")
        print(f"Test: FAILED, {reason}. {text[:300]}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
