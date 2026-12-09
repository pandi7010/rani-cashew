# Extra part of tools/ui_selftest.py: Colour Size autosave while RUNNING (no "Stop first", no question, file written, notice shown).
app._switch_page("Colour Size")
pump(0.5)
app._on_start_stop()
pump(0.5)
print("== autosave while RUNNING: state", app.shared_state.phase)
asked_before = len(asked)
var = app.cs_vars[("grade", "W320", "l_max")]
before = app.shared_state.size_config["grades"]["W320"]["l_max"] if "W320" in (app.shared_state.size_config.get("grades") or {}) else None
var.set("27.5")
pump(0.4)
print("  0.4 s after the key: not saved yet:", app.lbl_cs_unsaved.cget("text") != "")
pump(1.2)
saved = app.shared_state.size_config["grades"]["W320"]["l_max"]
on_disk = json.load(open(g.CFG_PATH))["size_config"]["grades"]["W320"]["l_max"]
print("  applied", before, "->", saved, "| in file:", on_disk, "| notice:", app.lbl_cs_saved.cget("text")[:40], "| question asked:", len(asked) != asked_before)
log_text = open(T / "logs" / "settings_changes.log").read() if (T / "logs" / "settings_changes.log").exists() else ""
print("  settings_changes.log has AUTOSAVE line:", "AUTOSAVE COLOUR & SIZE" in log_text)
var.set("abc")
pump(1.3)
print("  bad value: file keeps", json.load(open(g.CFG_PATH))["size_config"]["grades"]["W320"]["l_max"], "| notice:", app.lbl_cs_saved.cget("text")[:40])
var.set("27.5" if before is None else str(before))
pump(1.3)
app._on_start_stop()
pump(0.3)
