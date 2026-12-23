"""A long Triangle4XP run prints a line now and then, so that a batch's
stall kill (#268) does not take a long mesh for a hung one."""
import threading
import time

import O4_Mesh_Utils as MESH
import O4_UI_Utils as UI


def test_heartbeat_prints_until_done(monkeypatch):
    lines = []
    monkeypatch.setattr(UI, "vprint", lambda level, *a: lines.append(a))
    done = threading.Event()
    t = threading.Thread(target=MESH._heartbeat,
                         args=(done, "Triangle4XP", 0.001))
    t.start()
    time.sleep(0.4)
    done.set()
    t.join(2)
    assert not t.is_alive()
    assert lines and "Triangle4XP still running" in lines[0][0]
    n = len(lines)
    time.sleep(0.2)
    assert len(lines) == n  # stopped
