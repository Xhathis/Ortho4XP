"""#240: a lake's area is taken at its own latitude, so both tiles it
crosses agree whether it exceeds max_area."""
from shapely import affinity, geometry

import O4_Vector_Map as VMAP


def test_lake_across_a_border_has_one_area():
    # Uddjaure's box, 17.614-18.013 E, 65.834-66.092 N
    lake = geometry.box(17.614, 65.834, 18.013, 66.092)
    south = affinity.translate(lake, -17, -65)   # tile +65+017's frame
    north = affinity.translate(lake, -17, -66)   # tile +66+017's frame
    a = VMAP.polygon_km2(south, 65)
    b = VMAP.polygon_km2(north, 66)
    assert abs(a - b) < 1e-6 * a
    # about 520 km2 for the box at 65.96 N (28.7 x 18.1 km)
    assert 510 < a < 530


def test_area_follows_latitude_not_tile_middle():
    # a 0.1 x 0.1 degree square at the tile's north edge is smaller than
    # one at its south edge
    top = geometry.box(0.0, 0.9, 0.1, 1.0)
    bottom = geometry.box(0.0, 0.0, 0.1, 0.1)
    assert VMAP.polygon_km2(top, 66) < VMAP.polygon_km2(bottom, 66)
