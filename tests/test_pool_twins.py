"""#242: mesh nodes a pool step apart are one DSF point for every terrain
they are in, a water node first, so a land and a water patch beside each
other cannot keep two heights at one point (a crack)."""
import numpy

import O4_DSF_Utils as DSF


def _icoords(xy):
    a = numpy.zeros(5 * len(xy), numpy.uint16)
    for (i, (x, y)) in enumerate(xy):
        a[5 * i], a[5 * i + 1] = x, y
    return a


def test_twins_take_the_water_node_and_slivers_go():
    # 0 land (98.8 m) and 1 sea (0 m) at the same pool point; 2, 3, 4 apart
    ic = _icoords([(100, 0), (100, 0), (100, 500), (400, 0), (0, 300)])
    pools = {i: 0 for i in range(5)}
    types = numpy.array([1, 1 | 4, 1 | 4, 1, 4], numpy.uint8)
    tris = numpy.array([0, 2, 3,    # land, uses the land twin
                        1, 4, 2,    # sea, uses the sea twin
                        0, 1, 2])   # the sliver between them
    ttypes = numpy.array([0, 2, 0], numpy.uint8)
    (t, tt, n, twins) = DSF.merge_pool_twins(ic, pools, types, tris, ttypes)
    assert twins == 1 and n == 2
    assert t.tolist() == [1, 2, 3, 1, 4, 2]
    assert tt.tolist() == [0, 2]


def test_other_pools_and_points_are_left():
    ic = _icoords([(100, 0), (100, 0), (7, 9)])
    pools = {0: 0, 1: 1, 2: 0}    # same coordinates, but two pools
    tris = numpy.array([0, 1, 2])
    ttypes = numpy.array([0], numpy.uint8)
    (t, tt, n, twins) = DSF.merge_pool_twins(
        ic, pools, numpy.array([1, 1, 1], numpy.uint8), tris, ttypes)
    assert twins == 0 and n == 1 and t is tris


def test_two_land_twins_keep_the_first():
    ic = _icoords([(5, 5), (5, 5), (9, 9), (1, 7)])
    pools = {i: 3 for i in range(4)}
    tris = numpy.array([1, 2, 3, 0, 3, 2])
    (t, _, n, twins) = DSF.merge_pool_twins(
        ic, pools, numpy.ones(4, numpy.uint8), tris,
        numpy.zeros(2, numpy.uint8))
    assert twins == 1 and n == 2
    assert t.tolist() == [0, 2, 3, 0, 3, 2]


def test_an_unused_node_never_stands_for_the_point():
    # #255: node 0 (unused copy Triangle4XP keeps, 524 m, even a water
    # bit) and node 1 (used, 904 m) at one point: the triangles keep 1
    ic = _icoords([(5, 5), (5, 5), (9, 9), (1, 7)])
    pools = {i: 3 for i in range(4)}
    types = numpy.array([1 | 4, 1, 1, 1], numpy.uint8)
    tris = numpy.array([1, 2, 3])
    (t, _, n, twins) = DSF.merge_pool_twins(
        ic, pools, types, tris, numpy.zeros(1, numpy.uint8))
    assert twins == 1 and n == 1
    assert t.tolist() == [1, 2, 3]
