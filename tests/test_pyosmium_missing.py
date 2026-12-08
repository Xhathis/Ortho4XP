"""#167: without pyosmium, step 1 leaves a tile to Overpass, with a reason.

osmium was missing from requirements.txt, so a fresh install had no
pyosmium while osm_source defaults to geofabrik. The ImportError was no
GeofabrikError: it failed step 1 (after downloading the extract) instead of
falling back to Overpass.
"""
import sys
from types import SimpleNamespace

import pytest

import O4_Geofabrik as GEOFABRIK


@pytest.fixture
def no_osmium(monkeypatch):
    # None in sys.modules makes `import osmium` raise ImportError
    monkeypatch.setitem(sys.modules, "osmium", None)

    def no_index(*a, **k):
        raise AssertionError("the index was loaded (a download)")
    monkeypatch.setattr(GEOFABRIK, "load_index", no_index)


def test_reason_names_the_package(no_osmium):
    reason = GEOFABRIK.pyosmium_missing()
    assert "pip install osmium" in reason


def test_prepare_tiles_raises_geofabrik_error_before_any_download(no_osmium):
    with pytest.raises(GEOFABRIK.GeofabrikError, match="pyosmium"):
        GEOFABRIK.prepare_tiles({(55, 12): {"water": ["x"]}})


def test_step1_falls_back_to_overpass(no_osmium, monkeypatch):
    monkeypatch.setattr(GEOFABRIK, "osm_source", "geofabrik")
    monkeypatch.setattr(GEOFABRIK, "batch_prepared", False)
    monkeypatch.setattr(GEOFABRIK, "needed_layers",
                        lambda lat, lon, rl: {"water": ["x"]})
    logged = []
    monkeypatch.setattr(GEOFABRIK.UI, "lvprint",
                        lambda lvl, *a: logged.append(" ".join(map(str, a))))
    tile = SimpleNamespace(lat=55, lon=12, road_level=5)
    assert GEOFABRIK.prepare_tile(tile) is True
    assert any("WARNING" in m and "pyosmium" in m for m in logged)


def test_with_pyosmium_nothing_is_missing():
    pytest.importorskip("osmium")
    assert GEOFABRIK.pyosmium_missing() is None


def test_requirements_list_osmium():
    import os
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    with open(os.path.join(root, "requirements.txt"), encoding="utf-8") as f:
        assert any(line.startswith("osmium==") for line in f)
