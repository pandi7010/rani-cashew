#!/usr/bin/env python3
"""Switch off the GNOME keyboard shortcuts that let an operator leave the grader (Alt+Tab, Super, Alt+F2, workspaces, Ctrl+Alt+T ...).

    python3 kiosk/lock_shortcuts.py lock      save the current values, then clear the shortcuts
    python3 kiosk/lock_shortcuts.py unlock    put the saved values back (exactly as they were)
    python3 kiosk/lock_shortcuts.py status

Per user, no root needed. The backup is ~/.config/gsn_kiosk_shortcuts_backup.json (written once; a second `lock` never overwrites it).
KEPT on purpose: Alt+F4 (the program turns it into the EXIT password question) and Ctrl+Alt+F1-F6 (text consoles: the emergency way out, they
are not GNOME shortcuts). Changes only gsettings keys of the shortcut schemas, nothing else.
"""
import json
import subprocess
import sys
from pathlib import Path

BACKUP = Path.home() / ".config" / "gsn_kiosk_shortcuts_backup.json"
SCHEMAS = ("org.gnome.desktop.wm.keybindings", "org.gnome.shell.keybindings", "org.gnome.mutter.keybindings",
           "org.gnome.mutter.wayland.keybindings", "org.gnome.settings-daemon.plugins.media-keys")
KEEP = {("org.gnome.desktop.wm.keybindings", "close")}          # Alt+F4 -> program asks for the exit password
EXTRA = {("org.gnome.mutter", "overlay-key"): "''"}            # the Super key alone (Activities overview)


def gs(*args):
    return subprocess.run(["gsettings", *args], capture_output=True, text=True, timeout=10)


def keys_of(schema):
    out = gs("list-keys", schema)
    return out.stdout.split() if out.returncode == 0 else []


def is_shortcut(schema, key, value):
    """Only keys that hold key combinations: an array of strings ("@as [...]" / "['<Alt>Tab']") or the overlay key."""
    value = value.strip()
    return value.startswith("[") or value.startswith("@as")


def targets():
    found = {}
    for schema in SCHEMAS:
        for key in keys_of(schema):
            if (schema, key) in KEEP:
                continue
            value = gs("get", schema, key).stdout.strip()
            if value and is_shortcut(schema, key, value) and value not in ("@as []", "[]"):
                found[(schema, key)] = ("@as []", value)
    for (schema, key), empty in EXTRA.items():
        value = gs("get", schema, key).stdout.strip()
        if value and value != empty:
            found[(schema, key)] = (empty, value)
    return found


def lock():
    found = targets()
    if BACKUP.exists():
        saved = json.loads(BACKUP.read_text())
    else:
        saved = {f"{s}|{k}": old for (s, k), (_, old) in found.items()}
        BACKUP.parent.mkdir(parents=True, exist_ok=True)
        BACKUP.write_text(json.dumps(saved, indent=1))
    done = 0
    for (schema, key), (empty, _) in found.items():
        if gs("set", schema, key, empty).returncode == 0:
            done += 1
    print(f"locked: {done} shortcut setting(s) cleared; backup: {BACKUP} ({len(saved)} values)")


def unlock():
    if not BACKUP.exists():
        print("no backup found: nothing to restore (try: gsettings reset-recursively <schema>)")
        return 1
    saved, bad = json.loads(BACKUP.read_text()), 0
    for name, old in saved.items():
        schema, key = name.split("|", 1)
        if gs("set", schema, key, old).returncode != 0:
            bad += 1
    print(f"unlocked: {len(saved) - bad} value(s) restored, {bad} failed. The backup file is kept.")
    return 1 if bad else 0


def status():
    left = targets()
    print("LOCKED (no shortcut left in the checked schemas)" if not left else f"{len(left)} shortcut setting(s) still active:")
    for (schema, key), (_, value) in sorted(left.items()):
        print(f"  {schema.split('.')[-1]}.{key} = {value[:60]}")


if __name__ == "__main__":
    action = sys.argv[1] if len(sys.argv) > 1 else "status"
    sys.exit({"lock": lambda: lock() or 0, "unlock": unlock, "status": lambda: status() or 0}.get(action, lambda: print(__doc__) or 2)())
