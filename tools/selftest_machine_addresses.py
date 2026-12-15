# Extra part of tools/ui_selftest.py: type new addresses in the PLC diagnostics card, SAVE ADDRESSES, "restart" (a new MachineOutputs on the same file).
import json
import machine_outputs as _mo
mo = app.machine_outputs
app._ask_supervisor_password = lambda title: True
app._open_plc_diagnostics()
pump(0.5)
win = app._plc_diag_window
print("== addresses: file", mo.path, "| start", {d: mo.address(d) for d in _mo.DEVICES}, "| enabled", mo.enabled)
for d, a in zip(_mo.DEVICES, (145, 146, 147, 143, 144)):
    win.mo_vars[d].set(str(a))
pump(0.3)
print("  save button enabled after typing:", win.btn_mo_addr.enabled if hasattr(win.btn_mo_addr, "enabled") else "?")
win._mo_save_addresses()
pump(0.3)
print("  message:", win.lbl_mo.cget("text"))
print("  file now:", json.loads(open(mo.path).read())["addresses"])
again = _mo.MachineOutputs(app.controller, app.relay_output, path=mo.path, start_thread=False)
print("  after 'restart':", again.cfg["addresses"])
# typed but NOT saved, then ENABLE
for d, a in zip(_mo.DEVICES, (110, 111, 112, 113, 114)):
    win.mo_vars[d].set(str(a))
pump(0.3)
win._mo_toggle_enabled()
pump(0.3)
print("  typed-not-saved then ENABLE -> enabled:", mo.enabled, "| used:", {d: mo.address(d) for d in _mo.DEVICES}, "| shown:", {d: v.get() for d, v in win.mo_vars.items()})
print("  message:", win.lbl_mo.cget("text"))
mo.set_enabled(False)
