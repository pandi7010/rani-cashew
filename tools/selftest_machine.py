# Extra part of tools/ui_selftest.py: MACHINE card on the (fake) PLC: AUTO START = SYSTEM ON with the 10 s / 5 s delays, STOP = all OFF,
# MANUAL latch buttons, nothing written while MACHINE OUTPUTS is OFF. Grading is only watched, never changed.
import machine_sequence as ms
card, mo = app.machine_card, app.machine_outputs
print("  machine_outputs settings file:", mo.path)
assert str(mo.path).startswith(str(T)), "the self-test would write the owner's machine_outputs.json"
card.mode_path = T / "machine_mode.json"          # never the owner's file
mo.cfg["motor_gap_s"], mo.cfg["motor_to_feeder_s"], mo.cfg["feeder_gap_s"], mo.cfg["stop_gap_s"] = 1.0, 1.0, 0.5, 0.5          # short, only for this test
app._switch_page("Home")
pump(0.5)
card._set_mode(ms.AUTO)
app._on_start_stop()
pump(0.8)
print("== machine card (fake PLC): MACHINE OUTPUTS off ->", card.lbl_status.cget("text").split("\n")[-1][:70], "| devices ON:", [d for d in mo.on if mo.on[d]])
app._on_start_stop()
pump(0.5)
print("  enable:", repr(mo.set_enabled(True)), "| reserved:", sorted(app.relay_output.reserved_addresses))
app._on_start_stop()                              # START
pump(0.5)
print("  0.5 s after START:", [d for d in mo.on if mo.on[d]])
pump(1.0)
print("  1.5 s:", [d for d in mo.on if mo.on[d]])
pump(2.5)
print("  4 s:", [d for d in mo.on if mo.on[d]], "| coils:", {a: plc.coils.get(a) for a in (140, 141, 142, 143, 144)})
shot(app, "30_home_machine_real")
app._on_start_stop()                              # STOP
pump(0.7)
print("  0.7 s after STOP:", [d for d in mo.on if mo.on[d]])
pump(2.5)
print("  after STOP:", [d for d in mo.on if mo.on[d]], "| grading", app.shared_state.phase)
card._set_mode(ms.MANUAL)
card._toggle("Feeder 3")
pump(0.5)
print("  MANUAL Feeder 3:", mo.on["Feeder 3"])
card._all_off()
pump(0.5)
print("  ALL SWITCH OFF:", [d for d in mo.on if mo.on[d]])
print("  disable:", repr(mo.set_enabled(False)))
