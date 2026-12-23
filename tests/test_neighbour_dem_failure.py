"""A built neighbour's elevation that cannot be read fails the tile's
step 1 instead of leaving a border step (#245)."""
import types

import pytest

import O4_DEM_Utils as DEM


def _raise(*args, **kwargs):
    raise DEM.DEMError("Kartverket answered 504")


def test_shared_edge_fails_for_a_built_neighbour(monkeypatch):
    calls = []

    def harmonise(dem, neighbour):
        calls.append(neighbour(1, 0))
        return 0

    monkeypatch.setattr(DEM, "harmonise_edges", harmonise)
    share_edges = DEM.DEM.share_edges
    monkeypatch.setattr(DEM, "DEM", _raise)
    me = types.SimpleNamespace(lat=61, lon=6)
    with pytest.raises(DEM.NeighbourDEMError, match="61.007|\\+61\\+007"):
        share_edges(me, lambda lat, lon: ("Best", True))
    # a neighbour without a tile config is not read at all
    share_edges(me, lambda lat, lon: None)
    assert calls == [None]


def test_lakes_fail_only_for_a_built_neighbour(monkeypatch):
    monkeypatch.setattr(DEM, "DEM", _raise)
    monkeypatch.setattr(DEM.UI, "lvprint", lambda *a, **k: None)
    built = DEM.AreaAltitudes(None, 61, 6, lambda lat, lon: ("Best", True),
                              required=lambda lat, lon: True)
    with pytest.raises(DEM.NeighbourDEMError):
        built.dem(1, 0)
    never = DEM.AreaAltitudes(None, 61, 6, lambda lat, lon: ("Best", True),
                              required=lambda lat, lon: False)
    assert never.dem(1, 0) is None  # as before: levelled from this tile
    old = DEM.AreaAltitudes(None, 61, 6, lambda lat, lon: ("Best", True))
    assert old.dem(1, 0) is None


def test_it_is_a_dem_error():
    # step 1's handler catches DEMError: the tile stops, red flag
    assert issubclass(DEM.NeighbourDEMError, DEM.DEMError)
