"""Inland water smoothing (Mesh_Utils.smooth_water_altitudes)."""
import random

import numpy

import O4_Mesh_Utils as MESH


def vertices_with(z):
    v = numpy.zeros(6 * len(z))
    v[0::6] = v[1::6] = 0.5  # inside the tile
    v[2::6] = z
    v[5::6] = 99.0  # other columns untouched
    return v


# A strip of 6 triangles over 8 vertices, plus a land vertex (8).
TRIS = {(0, 1, 2), (1, 3, 2), (2, 3, 4), (3, 5, 4), (4, 5, 6), (5, 7, 6)}
Z = [10.0, 12.0, 11.0, 15.0, 9.0, 14.0, 13.0, 8.0, 500.0]


def test_does_not_depend_on_order_or_numbering():
    a = vertices_with(Z)
    MESH.smooth_water_altitudes(a, TRIS, 10)
    # The same mesh with its vertices renumbered.
    perm = list(range(9))
    random.Random(3).shuffle(perm)
    zp = [0.0] * 9
    for (i, p) in enumerate(perm):
        zp[p] = Z[i]
    b = vertices_with(zp)
    MESH.smooth_water_altitudes(
        b, {tuple(perm[i] for i in t) for t in TRIS}, 10)
    assert numpy.allclose([b[6 * perm[i] + 2] for i in range(9)], a[2::6],
                          rtol=0, atol=1e-12)


def test_smooths_water_only():
    v = vertices_with(Z)
    MESH.smooth_water_altitudes(v, TRIS, 10)
    z = v[2::6]
    assert z[8] == 500.0  # land vertex
    assert (v[5::6] == 99.0).all()
    assert numpy.ptp(z[:8]) < 0.2 * numpy.ptp(Z[:8])
    assert min(Z[:8]) <= z[:8].min() and z[:8].max() <= max(Z[:8])


def test_flat_lake_stays_flat_and_no_water():
    v = vertices_with([7.5] * 8 + [3.0])
    MESH.smooth_water_altitudes(v, TRIS, 10)
    assert (v[2::6] == [7.5] * 8 + [3.0]).all()
    w = vertices_with(Z)
    MESH.smooth_water_altitudes(w, set(), 10)
    MESH.smooth_water_altitudes(w, TRIS, 0)
    assert (w[2::6] == Z).all()


def test_smoothing_keeps_water_near_its_dem():
    # #230: a long chain of water triangles from 520 m down to 0 m; sweeps
    # spread along it, no vertex may end more than the limit from its DEM
    n = 40
    a = numpy.zeros(6 * n)
    a[0::6] = a[1::6] = 0.5
    a[2::6] = numpy.where(numpy.arange(n) < 20, 520.0, 0.0)
    tris = {(i, i + 1, i + 2) for i in range(n - 2)}
    z_dem = MESH.smooth_water_altitudes(a, tris, 10)
    assert list(z_dem[:2]) == [520.0, 520.0]
    shift = numpy.abs(a[2::6] - z_dem)
    assert shift.max() <= MESH.WATER_SMOOTH_MAX_SHIFT + 1e-9
    assert shift.max() > 9.0   # it did smooth


def test_border_vertices_keep_their_dem_altitude():
    # #243: a river crossing the tile's east border. Its border vertices
    # (x = 1) keep their DEM altitude, which the neighbour has too; the
    # others are smoothed as before.
    z = [20.0, 18.0, 16.0, 10.0, 12.0, 8.0, 9.0, 4.0]
    v = vertices_with(z + [500.0])
    v[6 * 6] = v[6 * 7] = 1.0          # vertices 6 and 7 on x = 1
    v[6 * 1 + 1] = 0.0                 # vertex 1 on y = 0
    MESH.smooth_water_altitudes(v, TRIS, 10)
    out = v[2::6]
    assert (out[[1, 6, 7]] == [18.0, 9.0, 4.0]).all()
    assert (out[[0, 2, 3, 4, 5]] != numpy.array(z)[[0, 2, 3, 4, 5]]).all()
    # without the border every water vertex moves (dev's behaviour)
    w = vertices_with(z + [500.0])
    MESH.smooth_water_altitudes(w, TRIS, 10)
    assert w[6 * 7 + 2] != 4.0


def test_both_tiles_agree_on_a_shared_border_vertex():
    # The same river point seen from each tile: different water networks,
    # same DEM altitude on the border, same result.
    west = vertices_with([30.0, 25.0, 28.0, 20.0, 22.0, 15.0, 16.0, 12.0])
    west[6 * 7] = 1.0
    east = vertices_with([12.0, 2.0, 3.0, 1.0, 0.0, 1.0, 0.0, 0.0])
    east[6 * 0] = 0.0
    MESH.smooth_water_altitudes(west, TRIS, 10)
    MESH.smooth_water_altitudes(east, TRIS, 10)
    assert west[6 * 7 + 2] == east[6 * 0 + 2] == 12.0
