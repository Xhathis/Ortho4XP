"""#261: a levelled road area's nodes on the tile edge take the ground on
the edge, not a lane width inside (each tile shifted into itself: a step
of the gradient times 7-10 m at the border)."""
import types

import numpy

import O4_Vector_Map as VMAP


def test_edge_nodes_take_the_ground_on_the_line():
    dem = types.SimpleNamespace(alt_vec=lambda w: numpy.asarray(w)[:, 0] * 1000.0)
    # a road area outline cut at the east edge x = 1, ground rising east
    way = numpy.array([[0.99, 0.5], [1.0, 0.5], [1.0, 0.5001], [0.99, 0.5001],
                       [0.99, 0.5]])
    alt = VMAP.road_area_alt(dem, way, 5)
    assert alt[1] == 1000.0 and alt[2] == 1000.0
    inside = numpy.abs(alt[[0, 3, 4]] - 990.0)
    assert inside.max() > 0  # the shift is kept inside
    # the same outline in the eastern tile (x = 0 there) gets the same
    west = way.copy()
    west[:, 0] = 1.0 - west[:, 0]
    dem_e = types.SimpleNamespace(
        alt_vec=lambda w: (1.0 + numpy.asarray(w)[:, 0]) * 1000.0)
    assert VMAP.road_area_alt(dem_e, west, 5)[1] == 1000.0
