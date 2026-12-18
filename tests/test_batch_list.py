"""#222: a batch builds each listed tile once; #223: Stop between tiles."""
import O4_Tile_Utils as TILE
import O4_UI_Utils as UI


def _sequential(monkeypatch, fake_one):
    lines = []
    monkeypatch.setattr(
        UI, "lvprint", lambda level, *a: lines.append(" ".join(map(str, a))))
    monkeypatch.setattr(TILE, "batch_parallel_tiles", 1)
    monkeypatch.setattr(TILE, "_build_one_tile", fake_one)
    monkeypatch.setattr(TILE, "write_leftover_tiles", lambda tiles: None)
    UI.is_working = False
    return lines


def test_valid_tiles_drops_repeats_and_non_tiles(monkeypatch):
    monkeypatch.setattr(UI, "lvprint", lambda *a: None)
    assert TILE._valid_tiles(
        [(1, 2), [3, 4], (1, 2), (95, 200), (-90, -180), (89, 179)]
    ) == [(1, 2), (3, 4), (-90, -180), (89, 179)]


def test_a_tile_listed_twice_is_built_once(monkeypatch):
    runs = []
    _sequential(monkeypatch,
                lambda tile, lat, lon, *f: runs.append((lat, lon)))
    assert TILE.build_tile_list(None, [(1, 2), (1, 2), (3, 4)],
                                0, 0, 0, 1, 0, 0) == 1
    assert runs == [(1, 2), (3, 4)]


def test_only_non_tiles_build_nothing(monkeypatch):
    runs = []
    lines = _sequential(monkeypatch,
                        lambda tile, lat, lon, *f: runs.append((lat, lon)))
    assert TILE.build_tile_list(None, [(95, 200)], 0, 0, 0, 1, 0, 0) == 0
    assert runs == []
    assert "ERROR: no tile to build in the batch list." in lines


def test_stop_after_a_tile_ends_the_batch(monkeypatch):
    runs = []

    def fake_one(tile, lat, lon, *flags):
        # Stop pressed while the tile's last step ended: it still passed.
        runs.append((lat, lon))
        UI.stop_requested = True
        UI.red_flag = True
        return None

    monkeypatch.setattr(TILE, "_remove_from_todo_map", lambda lat, lon: None)
    monkeypatch.setattr(UI, "exit_message_and_bottom_line", lambda *a: None)
    lines = _sequential(monkeypatch, fake_one)
    try:
        assert TILE.build_tile_list(None, [(1, 2), (3, 4), (5, 6)],
                                    0, 0, 0, 1, 0, 0) == 0
    finally:
        (UI.stop_requested, UI.red_flag) = (False, False)
    assert runs == [(1, 2)]
    assert "Batch stopped." in lines


def test_scheduler_error_stops_the_running_workers(monkeypatch, tmp_path):
    # #224: Popen refused for the second tile (antivirus, full disk); the
    # first worker used to go on building on its own.
    import types
    import pytest
    import O4_File_Names as FNAMES
    monkeypatch.setattr(FNAMES, "Tmp_dir", str(tmp_path))
    monkeypatch.setattr(UI, "lvprint", lambda *a: None)
    monkeypatch.setattr(UI, "vprint", lambda *a: None)
    procs = []

    class Proc:  # a worker still building
        pid = 1

        def poll(self):
            return None

    def popen(*args, **kwargs):
        if procs:
            raise OSError("access denied")
        procs.append(Proc())
        return procs[-1]

    killed = []
    monkeypatch.setattr(TILE.subprocess, "Popen", popen)
    monkeypatch.setattr(TILE, "_kill_process_tree", killed.append)
    UI.stop_requested = False
    with pytest.raises(OSError):
        TILE._run_batch_phase(
            types.SimpleNamespace(custom_build_dir=""), [(1, 2), (3, 4)],
            (0, 0, 0, 1, 0, 0), 2, last_phase=True, context_file="")
    assert killed == procs
