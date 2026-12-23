"""#268: a batch stops a worker whose log has not grown for
O4_WORKER_STALL_HOURS (default 3): a hung download or tool held its slot
and the chunk for good."""
import O4_Tile_Utils as TILE


def test_stalled_only_after_the_limit(tmp_path, monkeypatch):
    monkeypatch.delenv("O4_WORKER_STALL_HOURS", raising=False)
    log = tmp_path / "w.log"
    log.write_text("start\n")
    seen = [0, 1000.0]
    assert not TILE._worker_stalled(str(log), seen, now=1000.0)  # grew
    assert seen[0] == log.stat().st_size
    assert not TILE._worker_stalled(str(log), seen, now=1000.0 + 2.9 * 3600)
    assert TILE._worker_stalled(str(log), seen, now=1000.0 + 3.1 * 3600)
    log.write_text("start\nmore\n")
    assert not TILE._worker_stalled(str(log), seen, now=1000.0 + 3.2 * 3600)


def test_setting_and_off(tmp_path, monkeypatch):
    log = tmp_path / "w.log"
    log.write_text("x")
    monkeypatch.setenv("O4_WORKER_STALL_HOURS", "0")
    seen = [1, 0.0]
    assert not TILE._worker_stalled(str(log), seen, now=1e9)
    monkeypatch.setenv("O4_WORKER_STALL_HOURS", "0.5")
    assert TILE.worker_stall_hours() == 0.5
    assert TILE._worker_stalled(str(log), [1, 0.0], now=3600.0)
    monkeypatch.setenv("O4_WORKER_STALL_HOURS", "soon")
    assert TILE.worker_stall_hours() == 3.0
