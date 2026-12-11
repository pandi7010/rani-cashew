# Extra part of tools/ui_selftest.py: EXIT needs the exit password.
import supervisor
import app_paths
import tkinter.simpledialog as sd
supervisor.set_password(app_paths.MACHINE_CONFIG_PATH, "test-4711", supervisor.EXIT_KEY)      # temporary settings of the self-test
closed = []
app._on_close = lambda *a, **k: closed.append(1)
errors = []
g.messagebox.showerror = lambda title, text="", **k: errors.append(text)
print("== exit password")
for typed in (None, "wrong", "test-4711"):
    sd.askstring = lambda *a, _t=typed, **k: _t
    before = len(asked)
    app._on_exit()
    print(f"  typed {typed!r}: closed={bool(closed)} | 'Close the grader' asked={len(asked) > before} | error shown={bool(errors)}")
    closed.clear(); errors.clear()
