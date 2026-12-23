"""A worker that dies in native code (0xC0000005) is started once more
before its tile counts as failed (review 2026-12-23 part 1, R2)."""
import pytest

import O4_File_Names as FNAMES
import O4_Tile_Utils as TILE
from test_overpass_batch_retry import FakeTile

A, B = (60, 0), (62, 5)
CRASH = 3221225477


def fake_workers(monkeypatch, codes):
    """codes[(tile, phase)]: the exit codes of its successive runs (the
    last one repeats); 0 by default. Returns the started (phase, tile)."""
    started = []

    class Proc:
        def __init__(self, args, **kw):
            i = args.index("--batch-worker")
            self.t = (int(args[i + 1]), int(args[i + 2]))
            self.phase = 0 if "1" in args[i + 3][:2] else 1
            started.append((self.phase, self.t))
            runs = codes.get((self.t, self.phase), [0])
            n = started.count((self.phase, self.t)) - 1
            self.code = runs[min(n, len(runs) - 1)]

        def poll(self):
            return self.code

    monkeypatch.setattr(TILE.subprocess, "Popen", Proc)
    return started


@pytest.fixture
def batch(lines, monkeypatch, tmp_path):  # noqa: F811
    monkeypatch.setattr(FNAMES, "Tmp_dir", str(tmp_path))
    monkeypatch.setattr(TILE.time, "sleep", lambda s: None)
    monkeypatch.setattr(TILE, "batch_parallel_tiles", 2)
    return lines


def test_native_crash_codes():
    assert TILE.native_crash(CRASH)
    assert TILE.native_crash(0xC0000374) and TILE.native_crash(-11)
    for code in (None, 0, 1, 5, 11, 14, -9, -15):
        assert not TILE.native_crash(code)


def test_crash_once_then_built(batch, monkeypatch, tmp_path):
    started = fake_workers(monkeypatch, {(A, 1): [CRASH, 0]})
    assert TILE.build_tile_list(FakeTile(), [A, B], 1, 1, 1, 1, 0, 0) == 1
    assert started.count((1, A)) == 2 and started.count((0, A)) == 1
    assert any("worker crashed" in l and "0xc0000005" in l for l in batch)
    assert any("Tiles built: 2, failed: 0." in l for l in batch)


def test_second_crash_fails(batch, monkeypatch):
    started = fake_workers(monkeypatch, {(A, 0): [CRASH]})
    assert TILE.build_tile_list(FakeTile(), [A, B], 1, 1, 1, 1, 0, 0) == 0
    assert started.count((0, A)) == 2 and (1, A) not in started
    assert any("worker exit code 3221225477" in l for l in batch)
