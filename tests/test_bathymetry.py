"""#164: XP12 water depth at the barycentre of a sea triangle walled in by land.

recut_water_tris splits a sea triangle with land on all three edges at its
barycentre. The new node got the raw triangle type (2) instead of its bit
(1 << 2 = 4), so compute_depth_ratio_bounds_from_masks did not take it for
a sea node: it kept the default depth 255, the deepest water of the tile,
right next to the shore.
"""
import os
from types import SimpleNamespace

import numpy
from PIL import Image

import O4_Bathymetry as BATHY
import O4_File_Names as FNAMES
import O4_Geo_Utils as GEO

SEA, LAND = 2, 0


def _walled_sea(lon=12.5, lat=55.5, d=0.001):
    """Sea triangle 0-1-2, a land triangle on each of its edges."""
    pts = [(lon, lat), (lon + d, lat), (lon, lat + d),          # sea
           (lon + d, lat - d), (lon + d, lat + d), (lon - d, lat)]  # land
    node_coords = numpy.array(
        [v for (x, y) in pts for v in (x, y, 0, 0, 0)], dtype=float)
    tri_idx = numpy.array([0, 1, 2, 1, 0, 3, 2, 1, 4, 0, 2, 5],
                          dtype=numpy.uint32)
    tri_types = numpy.array([SEA, LAND, LAND, LAND], dtype=numpy.uint32)
    return node_coords, tri_idx, tri_types


def test_barycentre_of_a_walled_sea_triangle_is_a_sea_node():
    (nbr_nodes, coords, node_types, is_coast, nbr_tris, tri_idx,
     tri_types) = BATHY.recut_water_tris(*_walled_sea())
    assert nbr_nodes == 7 and nbr_tris == 6  # split in three
    assert node_types[6] == 1 << SEA
    assert not is_coast[6]
    assert list(tri_types).count(SEA) == 3


def test_barycentre_depth_comes_from_the_distance_mask(tmp_path, monkeypatch):
    (nbr_nodes, coords, node_types, is_coast, nbr_tris, tri_idx,
     tri_types) = BATHY.recut_water_tris(*_walled_sea())
    tile = SimpleNamespace(lat=55, lon=12, mask_zl=14, ratio_bathy=1.0)
    monkeypatch.setattr(FNAMES, "mask_dir", lambda lat, lon: str(tmp_path))
    attr = GEO.wgs84_to_orthogrid(coords[31], coords[30], tile.mask_zl)
    Image.fromarray(numpy.full((4096, 4096), 3, dtype=numpy.uint8)).save(
        os.path.join(tmp_path, FNAMES.distance_mask(*attr)))
    node_bathy = BATHY.compute_depth_ratio_bounds_from_masks(
        nbr_nodes, coords, node_types, tile)
    # 3 from the mask, not the default 255 (deepest water)
    assert node_bathy[6] == 3
    assert BATHY.set_depth_ratio(6, is_coast, node_bathy, tile) < 1
