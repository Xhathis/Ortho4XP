"""#227: the GUI's batch Delete reports what it did, asks before tiles."""
import types

import O4_GUI_Utils as GUI
import O4_UI_Utils as UI


def _trash(monkeypatch, ticked, results, working=0, answer=True):
    printed, asked, calls = [], [], []
    monkeypatch.setattr(UI, "vprint", lambda level, *a: printed.append(a[0]))
    monkeypatch.setattr(UI, "is_working", working)
    monkeypatch.setattr(GUI.messagebox, "askokcancel",
                        lambda *a, **k: asked.append(a) or answer)
    kinds = {"OSM data": "delete_osm_data", "Mask data": "delete_mask_data",
             "Jpeg imagery": "delete_jpeg_imagery",
             "Tile (whole)": "delete_tile_whole",
             "Tile (textures)": "delete_tile_textures"}
    fake = types.SimpleNamespace(
        dico_tiles_todo={(1, 2): None}, grouped=False,
        v_={k: types.SimpleNamespace(get=lambda k=k: k in ticked)
            for k in kinds})
    for (kind, method) in kinds.items():
        setattr(fake, method, lambda lat, lon, kind=kind:
                calls.append(kind) or results.get(kind))
    GUI.Ortho4XP_Earth_Preview.trash(fake)
    return printed, asked, calls


def test_deleted_data_is_reported_when_the_last_kind_had_none(monkeypatch):
    (printed, asked, calls) = _trash(
        monkeypatch, {"OSM data", "Jpeg imagery"}, {"OSM data": True})
    assert calls == ["OSM data", "Jpeg imagery"]
    assert printed == ["Selected cached data removed."]
    assert asked == []


def test_tile_deletion_asks_first(monkeypatch):
    (printed, asked, calls) = _trash(
        monkeypatch, {"Tile (whole)"}, {}, answer=False)
    assert len(asked) == 1 and calls == []


def test_nothing_is_deleted_during_a_build(monkeypatch):
    (printed, asked, calls) = _trash(monkeypatch, {"OSM data"}, {}, working=1)
    assert calls == [] and asked == []
    assert printed == ["Unable to erase data while a build is running."]
