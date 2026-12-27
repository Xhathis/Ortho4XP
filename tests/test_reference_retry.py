"""#288: a colour reference that does not come is asked for again, and is
missing imagery (the batch tries the tile again), not a broken conversion."""
import types

import pytest
from PIL import Image

import O4_Imagery_Utils as IMG
import O4_Tile_Utils as TILE
import O4_UI_Utils as UI


@pytest.fixture
def server(monkeypatch):
    s = types.SimpleNamespace(answers=[], asked=0, waits=[])

    def get(*a, **k):
        s.asked += 1
        ok = s.answers.pop(0) if s.answers else 0
        return (ok, Image.new("RGB", (256, 256), (9, 9, 9) if ok else "white"))
    monkeypatch.setattr(IMG, "get_wmts_image", get)
    monkeypatch.setattr(IMG, "_sleep_unless_stopped",
                        lambda w: s.waits.append(w) or True)
    monkeypatch.setattr(IMG, "REFERENCE_WAITS", (5, 15, 40, 60))
    monkeypatch.setattr(UI, "red_flag", False)
    return s


def test_a_refused_picture_is_asked_for_again(server):
    server.answers = [0, 0, 1]
    assert IMG._fetch_reference(14, 1, 2, {}).getpixel((0, 0)) == (9, 9, 9)
    assert server.waits == [5, 15]


def test_only_one_texture_waits_out_an_outage(server):
    assert IMG._fetch_reference(14, 1, 2, {}) is None
    assert server.waits == list(IMG.REFERENCE_WAITS)
    n = server.asked
    assert IMG._fetch_reference(14, 1, 3, {}) is None
    assert server.asked == n + 1 and len(server.waits) == 4
    server.answers = [1]  # it answers again: a later failure is waited for
    assert IMG._fetch_reference(14, 1, 4, {}) is not None
    server.answers = [0, 1]
    assert IMG._fetch_reference(14, 1, 5, {}) is not None
    assert server.waits[4:] == [5]


def test_stop_ends_the_wait(server, monkeypatch):
    monkeypatch.setattr(IMG, "_sleep_unless_stopped", lambda w: False)
    assert IMG._fetch_reference(14, 1, 2, {}) is None
    assert server.asked == 1


def test_it_counts_as_missing_imagery(monkeypatch):
    monkeypatch.setattr(IMG, "failed_conversions", [])
    monkeypatch.setattr(IMG, "missing_references", [])
    monkeypatch.setattr(UI, "lvprint", lambda *a: None)
    monkeypatch.setattr(IMG, "colour_reference", lambda *a: None)
    monkeypatch.setattr(IMG, "convert_texture", lambda t, x, y, zl, c:
                        IMG.colour_reference3(t, x, y, zl, "colour_field"))
    TILE._convert_task(None, 16, 32, 16, "GO2")
    assert len(IMG.missing_references) == 1 and not IMG.failed_conversions

    def broken(*a):
        raise OSError("disk full")
    monkeypatch.setattr(IMG, "convert_texture", broken)
    TILE._convert_task(None, 16, 32, 16, "GO2")
    assert len(IMG.failed_conversions) == 1
    assert len(IMG.missing_references) == 1
