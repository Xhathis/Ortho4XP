"""#225: progress from worker threads, and closing the window mid-build."""
import queue
import threading
import types

import O4_UI_Utils as UI


def test_progress_bar_queues_the_value(monkeypatch):
    gui = types.SimpleNamespace(pgrb_queue=queue.Queue())
    monkeypatch.setattr(UI, "gui", gui)
    worker = threading.Thread(target=UI.progress_bar, args=(2, 40))
    worker.start()
    worker.join()
    assert gui.pgrb_queue.get_nowait() == (2, 40)


def test_progress_bar_without_gui(monkeypatch):
    monkeypatch.setattr(UI, "gui", None)
    UI.progress_bar(1, 10)  # the command line: nothing to show


def _exit(monkeypatch, working, answer):
    import O4_GUI_Utils as GUI
    asked = []
    monkeypatch.setattr(GUI.messagebox, "askokcancel",
                        lambda *a, **k: asked.append(a) or answer)
    monkeypatch.setattr(GUI.FNAMES, "write_text_atomic", lambda *a, **k: None)
    monkeypatch.setattr(UI, "is_working", working)
    monkeypatch.setattr(UI, "red_flag", 0)
    monkeypatch.setattr(UI, "stop_requested", False)
    destroyed = []
    var = types.SimpleNamespace(get=lambda: "0")
    fake = types.SimpleNamespace(
        config_window=None, lat=var, lon=var, default_website=var,
        default_zl=var, custom_build_dir=var, callback_pgrb=None,
        callback_console=None, stdout_orig=None,
        after_cancel=lambda c: None, destroy=lambda: destroyed.append(1),
    )
    fake.set_red_flag = lambda: GUI.Ortho4XP_GUI.set_red_flag(fake)
    import sys
    monkeypatch.setattr(sys, "stdout", sys.stdout)  # exit_prg resets it
    fake.stdout_orig = sys.stdout
    GUI.Ortho4XP_GUI.exit_prg(fake)
    return asked, destroyed


def test_exit_during_a_build_asks_then_stops_it(monkeypatch):
    (asked, destroyed) = _exit(monkeypatch, 1, True)
    assert len(asked) == 1 and destroyed == [1]
    assert UI.stop_requested and UI.red_flag


def test_exit_during_a_build_can_be_cancelled(monkeypatch):
    (asked, destroyed) = _exit(monkeypatch, 1, False)
    assert len(asked) == 1 and destroyed == []
    assert not UI.stop_requested and not UI.red_flag


def test_exit_when_idle_does_not_ask(monkeypatch):
    (asked, destroyed) = _exit(monkeypatch, 0, False)
    assert asked == [] and destroyed == [1]
    assert not UI.stop_requested
