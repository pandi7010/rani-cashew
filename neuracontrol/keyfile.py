"""The machine key file downloaded from the TCM Vision app ("<Factory>_<Machine>_API_Key.json") -> Settings.

The file holds the machine ID, its API key and, for direct reporting, the Supabase address and public key. Nothing in it is
printed or logged. Old website files (without Supabase fields) still work: they give the website address from their endpoints.
"""
import json
from pathlib import Path
from urllib.parse import urlparse

from . import configuration as cfg

MAX_BYTES = 64 * 1024


class KeyFileError(ValueError):
    pass


def _origin(url):
    p = urlparse(str(url or "").strip())
    return f"{p.scheme}://{p.netloc}" if p.scheme and p.netloc else ""


def read(path):
    """Parsed file as a dict of the fields the connector uses. Raises KeyFileError with a plain reason."""
    path = Path(path)
    try:
        if path.stat().st_size > MAX_BYTES:
            raise KeyFileError("This file is too big to be a key file.")
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except OSError as exc:
        raise KeyFileError(f"Cannot read the file ({type(exc).__name__}).") from None
    except ValueError:
        raise KeyFileError("This is not a key file (not JSON).") from None
    if not isinstance(data, dict):
        raise KeyFileError("This is not a key file.")
    machine_id = str(data.get("machine_id") or "").strip()
    api_key = str(data.get("api_key") or "").strip()
    if not machine_id or not api_key:
        raise KeyFileError("The file has no machine ID or API key.")
    supa = data.get("supabase") if isinstance(data.get("supabase"), dict) else {}
    url = _origin(supa.get("url"))
    anon = str(supa.get("anon_key") or "").strip()
    if not (url and anon):                                       # website file
        endpoints = data.get("endpoints") if isinstance(data.get("endpoints"), dict) else {}
        url, anon = _origin(endpoints.get("heartbeat")), ""
    if not url.startswith("https://"):
        raise KeyFileError("The file has no https server address. Download it again from the TCM Vision app.")
    out = {"url": url, "machine_id": machine_id, "api_key": api_key, "anon_key": anon,
           "factory_name": str(data.get("factory_name") or ""), "machine_name": str(data.get("machine_name") or "")}
    for key in ("heartbeat_interval_seconds",):
        try:
            out["heartbeat_s"] = max(5, min(300, int(data[key])))
        except (KeyError, TypeError, ValueError):
            pass
    return out


def apply(settings, path):
    """New Settings = `settings` with the file's values (enabled and intervals other than the heartbeat stay as they were)."""
    values = read(path)
    new = cfg.Settings(**{**settings.__dict__, **values})
    problems = new.problems()
    if problems:
        raise KeyFileError("; ".join(problems))
    return new
