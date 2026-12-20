"""Settings of the cloud reporting: ~/.config/gsn_v21/neuracontrol.json (mode 600, outside git). The API key is never logged or printed."""
import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlparse

CONFIG_PATH = Path.home() / ".config" / "gsn_v21" / "neuracontrol.json"


@dataclass
class Settings:
    enabled: bool = False
    url: str = ""                    # https://host  (no path): the website, or the Supabase project (https://<ref>.supabase.co)
    machine_id: str = ""
    api_key: str = field(default="", repr=False)
    interval_s: int = 60             # telemetry
    heartbeat_s: int = 20
    idle_after_s: int = 30           # RUNNING with no cashew for this long = idle (owner 2026-12-12, configurable)
    # Public (anon) key of the Supabase project. Set = report straight to Supabase (TCM Vision app, 006_machine_connector.sql);
    # empty = report to the website's /api/v1. It is the same public key the app carries, not a secret, but it is not shown either.
    anon_key: str = field(default="", repr=False)
    remote_start_allowed: bool = False   # START from the app (10 s countdown at the machine). STOP from the app always works.
    factory_name: str = ""
    machine_name: str = ""

    def uses_supabase(self):
        return bool(self.anon_key.strip())

    def masked_key(self):
        return "" if not self.api_key else "*" * 10          # nothing of the key is shown

    def problems(self):
        out = []
        parsed = urlparse(self.url)
        if parsed.scheme != "https" or not parsed.netloc:
            out.append("URL must start with https://")
        if parsed.path not in ("", "/") or parsed.query:
            out.append("URL must be only the address, without a path")
        if not self.machine_id.strip():
            out.append("Machine ID is missing")
        if not self.api_key.strip():
            out.append("API key is missing")
        if parsed.netloc.endswith(".supabase.co") and not self.uses_supabase():
            out.append("Supabase address needs the public key: load the key file from the TCM Vision app")
        if not 10 <= self.interval_s <= 3600 or not 5 <= self.heartbeat_s <= 300 or self.idle_after_s < 1:
            out.append("Intervals out of range")
        return out

    def base_url(self):
        return self.url.rstrip("/")


def load(path=None) -> Settings:
    path = Path(path or CONFIG_PATH)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        known = Settings.__dataclass_fields__
        return Settings(**{k: v for k, v in data.items() if k in known})
    except (OSError, ValueError, TypeError):
        return Settings()


def save(settings: Settings, path=None):
    """Written with mode 600 from the first byte (the key is in it)."""
    path = Path(path or CONFIG_PATH)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(settings.__dict__, f, indent=2)
    os.replace(tmp, path)
    os.chmod(path, 0o600)
