"""#263: the water area limit is tested on the whole polygon, so both tiles
of a border keep a lake's piece (it was dropped by the tile holding the
small part)."""
from shapely import geometry

import O4_Vector_Utils as VECT

LIMIT = 1e-6
# a lake of 4e-4 (tile units) reaching 1e-3 x 5e-4 = 5e-7 across x = 1
LAKE = geometry.Polygon([(0.98, 0.5), (1.0005, 0.5), (1.0005, 0.5005),
                         (0.98, 0.5005)])


def _seeds(lake, whole):
    vm = VECT.Vector_Map()
    # the western tile's piece is big, the eastern (shifted) one small
    vm.encode_MultiPolygon({0: lake}, lambda w: w[:, 0] * 0, "WATER",
                           area_limit=LIMIT, check=False, whole_area=whole)
    return len(vm.seeds.get("WATER", []))


def test_small_piece_across_the_border_stays():
    east = geometry.Polygon([(x - 1, y) for (x, y) in LAKE.exterior.coords])
    assert _seeds(LAKE, True) == 1 and _seeds(east, True) == 1
    assert _seeds(east, False) == 0  # as before: dropped there


def test_small_lake_still_goes():
    pond = geometry.Polygon([(0.5, 0.5), (0.5005, 0.5), (0.5005, 0.5005),
                             (0.5, 0.5005)])
    assert _seeds(pond, True) == 0
