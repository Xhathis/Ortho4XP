"""An ArcticDEM or Best file is not made without the HGT that fills its
gaps (#247)."""
import types

import pytest

import O4_DEM_Utils as DEM


def _model(tmp_path, exists=False, rules=None):
    f = tmp_path / "N61E006_Best.tif"
    if exists:
        f.write_bytes(b"x")
    m = types.SimpleNamespace(tile_file=lambda lat, lon: str(f))
    if rules is not None:
        m.file_rules = lambda path: rules
        m.BEST_RULES = 237
    return m


def test_missing_hgt_fails_when_the_file_is_to_be_made(tmp_path, monkeypatch):
    monkeypatch.setattr(DEM, "viewfinder_no_land", lambda lat, lon: False)
    hgt = str(tmp_path / "N61E006.hgt")
    with pytest.raises(DEM.DEMError, match="gaps"):
        DEM._need_hgt_for(61, 6, hgt, _model(tmp_path), "ArcticDEM")
    # a Best file of older rules is made again: the HGT is needed
    with pytest.raises(DEM.DEMError):
        DEM._need_hgt_for(61, 6, hgt, _model(tmp_path, True, 186), "Best")


def test_no_failure_when_not_needed(tmp_path, monkeypatch):
    hgt = tmp_path / "N61E006.hgt"
    monkeypatch.setattr(DEM, "viewfinder_no_land", lambda lat, lon: False)
    DEM._need_hgt_for(61, 6, str(hgt), _model(tmp_path, True), "ArcticDEM")
    DEM._need_hgt_for(61, 6, str(hgt), _model(tmp_path, True, 237), "Best")
    hgt.write_bytes(b"x")
    DEM._need_hgt_for(61, 6, str(hgt), _model(tmp_path), "ArcticDEM")
    monkeypatch.setattr(DEM, "viewfinder_no_land", lambda lat, lon: True)
    DEM._need_hgt_for(61, 6, str(tmp_path / "none.hgt"), _model(tmp_path),
                      "ArcticDEM")  # sea for Viewfinder: nothing to fill
