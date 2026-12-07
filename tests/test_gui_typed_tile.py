"""#160: a tile typed in the coordinate boxes gets its own configuration.

Only a click on the map loaded a tile's config; a typed tile was built
with the settings of the tile shown before. The methods are called on a
stand-in for the main window (no Tk window is opened).
"""
from types import SimpleNamespace

import pytest

import O4_Config_Utils as CFG
import O4_File_Names as FNAMES
import O4_GUI_Utils as GUI
import O4_UI_Utils as UI

W = GUI.Ortho4XP_GUI


class Var:
    def __init__(self, value):
        self.value = value

    def get(self):
        return self.value


@pytest.fixture
def window(monkeypatch):
    monkeypatch.setattr(UI, "is_working", False)
    loads = []
    win = SimpleNamespace(lat=Var("64"), lon=Var("-52"), cfg_tile=(55, 12),
                          config_window=None, custom_build_dir=Var(""),
                          _typed_tile_job="job", loads=loads)
    win.load_tile_cfg = lambda lat, lon: (loads.append((lat, lon)),
                                          setattr(win, "cfg_tile", (lat, lon)))
    win._typed_lat_lon = lambda: W._typed_lat_lon(win)
    win.get_lat_lon = lambda check=True: W.get_lat_lon(win, check)
    return win


@pytest.mark.parametrize("lat, lon, want", [
    ("64", "-52", (64, -52)), ("6", "-52", (6, -52)), ("", "-52", None),
    ("-", "12", None), ("85", "12", None), ("55", "180", None),
    ("55", "x", None),
])
def test_typed_lat_lon(window, lat, lon, want):
    (window.lat.value, window.lon.value) = (lat, lon)
    assert W._typed_lat_lon(window) == want


def test_typed_tile_is_loaded(window):
    W._load_typed_tile(window)
    assert window.loads == [(64, -52)]
    assert window._typed_tile_job is None


def test_same_tile_is_not_loaded_again(window):
    window.cfg_tile = (64, -52)
    W._load_typed_tile(window)
    assert window.loads == []


def test_half_typed_tile_is_not_loaded(window):
    window.lat.value = "-"
    W._load_typed_tile(window)
    assert window.loads == []


def test_no_load_during_a_build(window, monkeypatch):
    monkeypatch.setattr(UI, "is_working", True)
    W._load_typed_tile(window)
    assert window.loads == []


def test_unsaved_changes_cancel_keeps_the_settings(window):
    window.config_window = SimpleNamespace(
        winfo_exists=lambda: True,
        check_unsaved_changes=lambda select_tile=False: "cancel")
    W._load_typed_tile(window)
    assert window.loads == []


def test_build_loads_the_typed_tile_first(window, monkeypatch):
    # Typed and built at once: the 600 ms pause had not ended.
    made = []
    monkeypatch.setattr(CFG, "Tile", lambda lat, lon, d: made.append(
        (lat, lon)) or "tile")
    assert W.tile_from_interface(window) == "tile"
    assert window.loads == [(64, -52)] and made == [(64, -52)]


def test_build_of_the_loaded_tile_loads_nothing(window, monkeypatch):
    window.cfg_tile = (64, -52)
    monkeypatch.setattr(CFG, "Tile", lambda lat, lon, d: "tile")
    assert W.tile_from_interface(window) == "tile"
    assert window.loads == []


def _config_window(tmp_path, monkeypatch, boxes, cfg_tile):
    """A config window stand-in. Both tiles have a config in tmp_path
    (different ZLs); the Tile Config tab equals cfg_tile's file."""
    from O4_Cfg_Vars import list_tile_vars
    files = {}
    for (lat, lon), zl in (((55, 12), "16"), ((64, -52), "17")):
        d = tmp_path / FNAMES.tile_dir(lat, lon)
        d.mkdir()
        lines = {v: str(CFG.get_cfg_variable(v)) for v in list_tile_vars}
        lines["default_zl"] = zl
        lines["mesh_zl"] = str(int(zl) + 1)
        (d / ("Ortho4XP_" + FNAMES.short_latlon(lat, lon) + ".cfg")).write_text(
            "".join(f"{k}={v}\n" for (k, v) in lines.items()))
        files[(lat, lon)] = lines
    tab = {k: Var(v) for (k, v) in files[cfg_tile].items()}
    parent = SimpleNamespace(
        cfg_tile=cfg_tile, get_lat_lon=lambda: boxes,
        custom_build_dir_entry=Var(str(tmp_path) + "/"))
    asked = []
    monkeypatch.setattr(CFG.messagebox, "askyesnocancel",
                        lambda *a, **k: asked.append(a) or None)
    win = SimpleNamespace(parent=parent, v_=tab)
    win.cfg_tile = lambda: CFG.Ortho4XP_Config.cfg_tile(win)
    win.set_value_type = lambda var, value: CFG.Ortho4XP_Config.set_value_type(
        win, var, value)
    return win, asked


def test_unsaved_check_compares_the_loaded_tile(tmp_path, monkeypatch):
    # The boxes show +64-052 already; the tab still holds +55+012's
    # settings, unchanged. The old check compared them with +64-052's
    # file and offered to save +55+012's settings into it.
    win, asked = _config_window(tmp_path, monkeypatch,
                                boxes=(64, -52), cfg_tile=(55, 12))
    assert CFG.Ortho4XP_Config.check_unsaved_changes(
        win, select_tile=True) is None
    assert asked == []


def test_unsaved_check_still_sees_a_change(tmp_path, monkeypatch):
    win, asked = _config_window(tmp_path, monkeypatch,
                                boxes=(64, -52), cfg_tile=(55, 12))
    win.v_["mesh_zl"].value = "19"
    assert CFG.Ortho4XP_Config.check_unsaved_changes(
        win, select_tile=True) == "cancel"
    assert len(asked) == 1
