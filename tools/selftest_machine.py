# Extra part of tools/ui_selftest.py: MACHINE card (simulated devices): AUTO start one by one with the START button, fault stops the
# sequence, ALL SWITCH OFF, reverse stop with the STOP button, MANUAL buttons. Grading is only watched, never changed.
import machine_sequence as ms
card = app.machine_card
card.mode_path = T / "machine_mode.json"          # never the owner's file
card.io.run_s, card.io.stop_s = 0.4, 0.2
app._switch_page("Home")
pump(0.5)
print("== machine card: mode", card.machine.mode, "| state", app.shared_state.phase)
card._set_mode(ms.AUTO)
pump(0.3)
app._on_start_stop()                              # the normal START button handler: grading RUNNING
pump(0.3)
print("  grading:", app.shared_state.phase, "| first writes:", card.io.writes[:2])
pump(3.5)
print("  all running:", [card.machine.state[d] for d in ms.DEVICES], "|", card.machine.status)
app._on_start_stop()                              # STOP (select-by-code: no hold needed)
pump(0.3)
print("  grading after STOP:", app.shared_state.phase)
pump(3.0)
print("  stop order:", [d for d, on in card.io.writes if not on], "| states:", [card.machine.state[d] for d in ms.DEVICES])
card.io.faults["Feeder 1"] = "simulated fault"
card.io.writes.clear()
app._on_start_stop()
pump(4.0)
print("  fault run: grading", app.shared_state.phase, "|", [card.machine.state[d] for d in ms.DEVICES], "|", card.machine.status)
print("  Feeder 3 ever switched ON:", ("Feeder 3", True) in card.io.writes)
shot(app, "30_home_machine_fault")
card._all_off()
card.io.faults["Feeder 1"] = ""
pump(1.0)
print("  after ALL SWITCH OFF:", [card.machine.state[d] for d in ms.DEVICES], "| grading still", app.shared_state.phase)
app._on_start_stop()
pump(0.5)
card._set_mode(ms.MANUAL)
card._toggle("Feeder 3")
pump(1.0)
print("  MANUAL Feeder 3:", card.machine.state["Feeder 3"], "| Motor 1:", card.machine.state["Motor 1"])
card._all_off()
pump(0.8)
