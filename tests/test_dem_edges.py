"""#239: neighbouring tiles share their edge line, computed alike from
both files, and corrupt or void edge lines are repaired."""
import types

import numpy

import O4_DEM_Utils as DEM


def _dem(alt, nodata=-32768.0):
    """A DEM-like object of a tile whose grid has samples on its edges."""
    alt = numpy.array(alt, dtype=numpy.float32)
    return types.SimpleNamespace(alt_dem=alt, x0=0.0, x1=1.0, y0=0.0, y1=1.0,
                                 nodata=nodata)


def _slope(n, base, dx=0.0, dy=0.0, seed=0):
    """n x n grid, rows from the north, gently sloped with some noise."""
    rng = numpy.random.default_rng(seed)
    y = numpy.linspace(1, 0, n)[:, None]
    x = numpy.linspace(0, 1, n)[None, :]
    return (base + dx * x + dy * y
            + rng.normal(0, 0.3, (n, n))).astype(numpy.float32)


def test_shared_edge_is_symmetric():
    rng = numpy.random.default_rng(1)
    (ea, ia, eb, ib) = (rng.normal(500, 50, 200) for _ in range(4))
    ea[::7] = 0.0
    eb[3::11] = numpy.nan
    a = DEM.shared_edge(ea, ia, 1 / 3600, eb, ib, 1 / 1200)
    b = DEM.shared_edge(eb, ib, 1 / 1200, ea, ia, 1 / 3600)
    assert numpy.allclose(a, b, equal_nan=True)


def test_shared_edge_rejects_corrupt_samples():
    # a zero edge line (N49W119's south row), a half one (N61W142's east
    # column), a void: the other file's sample is taken
    ia = numpy.array([1000.0, 2400.0, 800.0])
    ib = numpy.array([1004.0, 2390.0, 806.0])
    ea = numpy.array([0.0, 1200.0, numpy.nan])
    eb = numpy.array([1002.0, 2395.0, 803.0])
    s = DEM.shared_edge(ea, ia, 1.0, eb, ib, 1.0)
    assert s.tolist() == [1002.0, 2395.0, 803.0]


def test_shared_edge_both_corrupt_takes_the_inner_lines():
    # N35E137 and N36E137 both at two thirds of the height on 36 N
    s = DEM.shared_edge([600.0], [900.0], 1.0, [600.0], [906.0], 2.0)
    assert abs(s[0] - 902.0) < 1e-9


def test_shared_edge_two_plausible_lines_meet_halfway():
    s = DEM.shared_edge([250.0], [252.0], 1.0, [183.0], [181.0], 1.0)
    assert s[0] == 216.5


def _neighbours(tiles):
    return lambda i, j: tiles.get((i, j))


def test_neighbours_end_with_the_same_edge_and_a_sound_interior():
    n = 601  # the blend (0.01 degree) is 6 samples wide
    a = _slope(n, 1000.0, dx=30.0, seed=2)      # tile (0, 0)
    b = _slope(n, 1030.0, dx=30.0, seed=3)      # tile (1, 0), east
    b[:, 0] = a[:, -1] + 40.0                   # 40 m step at the border
    b[:, 1:] += 40.0
    a[100:200, -1] = 0.0                        # corrupt stretch in a
    da, db = _dem(a), _dem(b)
    raw_a, raw_b = _dem(a.copy()), _dem(b.copy())
    DEM.harmonise_edges(da, _neighbours({(1, 0): raw_b}))
    DEM.harmonise_edges(db, _neighbours({(-1, 0): raw_a}))
    assert numpy.allclose(da.alt_dem[:, -1], db.alt_dem[:, 0], atol=1e-3)
    # no cliff left between the edge and the line next to it
    # (20 m each side over 6 samples, and the noise; 20 m without blend)
    assert numpy.abs(da.alt_dem[:, -1] - da.alt_dem[:, -2]).max() < 8
    assert numpy.abs(db.alt_dem[:, 0] - db.alt_dem[:, 1]).max() < 8
    # beyond the blend the data are untouched
    k = int(round(DEM.EDGE_TAPER_DEG * (n - 1))) + 1
    assert numpy.array_equal(da.alt_dem[:, : n - k], a[:, : n - k])


def test_corrupt_line_over_a_sound_interior_is_only_replaced():
    n = 601
    a = _slope(n, 500.0, dx=5.0, seed=4)
    b = _slope(n, 505.0, dx=5.0, seed=5)
    b[:, 0] = a[:, -1]
    a[:, -1] *= 0.5                               # the half column
    da = _dem(a.copy())
    DEM.harmonise_edges(da, _neighbours({(1, 0): _dem(b)}))
    assert numpy.allclose(da.alt_dem[:, -1], b[:, 0], atol=1e-3)
    assert numpy.array_equal(da.alt_dem[:, :-1], a[:, :-1])


def test_a_void_edge_takes_the_neighbours_line():
    n = 31
    a = _slope(n, 100.0, seed=6)
    b = _slope(n, 100.0, seed=7)
    b[:, 0] = a[:, -1]
    a[5:9, -1] = -32768.0
    da = _dem(a.copy())
    DEM.harmonise_edges(da, _neighbours({(1, 0): _dem(b)}))
    assert numpy.allclose(da.alt_dem[5:9, -1], b[5:9, 0], atol=1e-3)


def test_no_neighbour_changes_nothing():
    a = _slope(31, 10.0, seed=8)
    da = _dem(a.copy())
    assert DEM.harmonise_edges(da, _neighbours({})) == 0
    assert numpy.array_equal(da.alt_dem, a)


def test_the_four_tiles_at_a_corner_agree_on_it():
    n = 41
    tiles = {}
    for (k, (i, j)) in enumerate(((0, 0), (1, 0), (0, 1), (1, 1))):
        tiles[(i, j)] = _slope(n, 300.0 + 10 * k, seed=10 + k)
    # a corrupt column on the 0/1 border, in the south and north tiles
    tiles[(0, 0)][:, -1] *= 0.5
    tiles[(0, 1)][:, -1] *= 0.5
    raw = {key: _dem(v.copy()) for (key, v) in tiles.items()}
    corners = []
    for (key, v) in tiles.items():
        d = _dem(v.copy())
        nbs = {(i - key[0], j - key[1]): raw[(i, j)] for (i, j) in raw
               if (i, j) != key}
        DEM.harmonise_edges(d, _neighbours(nbs))
        # the sample at the corner the four tiles share
        (x, y) = (1 - key[0], 1 - key[1])
        (r, c) = (int(round((1 - y) * (n - 1))), int(round(x * (n - 1))))
        corners.append(float(d.alt_dem[r, c]))
    assert max(corners) - min(corners) < 1e-3
    assert corners[0] > 250  # not a corrupt half value
