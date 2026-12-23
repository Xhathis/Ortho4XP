"""#257: a cached OSM layer that cannot be read went on as an empty layer
(no lakes, no sea, no levelled roads); it is made again instead, and a
custom file that cannot be read stops the tile."""
import O4_OSM_Utils as OSM
import O4_File_Names as FNAMES
import O4_UI_Utils as UI


import bz2
import os

import pytest


@pytest.mark.parametrize("cut", ["no end tag", "cut stream"])
def test_cut_cache_is_made_again(monkeypatch, cut):
    path = FNAMES.osm_cached(45, 7, "water")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    data = bz2.compress(b"<?xml version='1.0'?>\n<osm>\n"
                        b'<node id="1" lat="45.1" lon="7.1"/>\n')
    with open(path, "wb") as f:
        f.write(data if cut == "no end tag" else data[:len(data) // 2])
    monkeypatch.setattr(OSM, "_refresh_from_extract", lambda *a, **k: False)
    monkeypatch.setattr(OSM.EXTRACT, "cache_fits", lambda *a, **k: None)
    said = []
    monkeypatch.setattr(UI, "lvprint", lambda *a, **k: said.append(a))
    made = []
    monkeypatch.setattr(OSM, "_layer_from_extract",
                        lambda *a, **k: made.append(1) or 1)
    UI.red_flag = False
    layer = OSM.OSM_layer()
    assert OSM.OSM_queries_to_OSM_layer(['way["natural"="water"]'], layer,
                                        45, 7, cached_suffix="water") == 1
    assert made and not UI.red_flag
    assert any("could not be read" in " ".join(map(str, a)) for a in said)
