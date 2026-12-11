import importlib.util
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

path = Path(__file__).resolve().parent.parent / "kiosk" / "lock_shortcuts.py"
spec = importlib.util.spec_from_file_location("lock_shortcuts", path)
ls = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ls)


class FakeGsettings:
    """A tiny gsettings: values per (schema, key)."""

    def __init__(self):
        self.v = {("org.gnome.desktop.wm.keybindings", "switch-windows"): "['<Alt>Tab']",
                  ("org.gnome.desktop.wm.keybindings", "close"): "['<Alt>F4']",
                  ("org.gnome.desktop.wm.keybindings", "empty-one"): "@as []",
                  ("org.gnome.settings-daemon.plugins.media-keys", "terminal"): "['<Primary><Alt>t']",
                  ("org.gnome.settings-daemon.plugins.media-keys", "volume-step"): "6",
                  ("org.gnome.mutter", "overlay-key"): "'Super_L'"}

    def __call__(self, *args):
        cmd, rest = args[0], args[1:]
        out = mock.Mock(returncode=0, stdout="")
        if cmd == "list-keys":
            out.stdout = "\n".join(k for (s, k) in self.v if s == rest[0])
        elif cmd == "get":
            out.stdout = self.v[(rest[0], rest[1])]
        elif cmd == "set":
            self.v[(rest[0], rest[1])] = rest[2]
        return out


class KioskLockTest(unittest.TestCase):
    def test_lock_clears_shortcuts_keeps_alt_f4_and_other_settings_and_unlock_restores(self):
        fake = FakeGsettings()
        original = dict(fake.v)
        with tempfile.TemporaryDirectory() as d, mock.patch.object(ls, "gs", fake), mock.patch.object(ls, "BACKUP", Path(d) / "b.json"), \
                mock.patch.object(ls, "SCHEMAS", ("org.gnome.desktop.wm.keybindings", "org.gnome.settings-daemon.plugins.media-keys")):
            ls.lock()
            self.assertEqual(fake.v[("org.gnome.desktop.wm.keybindings", "switch-windows")], "@as []")
            self.assertEqual(fake.v[("org.gnome.settings-daemon.plugins.media-keys", "terminal")], "@as []")
            self.assertEqual(fake.v[("org.gnome.mutter", "overlay-key")], "''")
            self.assertEqual(fake.v[("org.gnome.desktop.wm.keybindings", "close")], "['<Alt>F4']")      # kept
            self.assertEqual(fake.v[("org.gnome.settings-daemon.plugins.media-keys", "volume-step")], "6")   # not a shortcut
            ls.lock()                                                                                     # a second lock keeps the first backup
            self.assertNotIn("@as []", json.loads((Path(d) / "b.json").read_text()).values())
            self.assertEqual(ls.unlock(), 0)
            self.assertEqual(fake.v, original)


if __name__ == "__main__":
    unittest.main()
