"""#289: a runway across the tile border has one profile in both tiles.

The edge rule of weighted_alt compared the longitude scaled by cos(lat) with
1, so it never acted at the east edge: at -42+173/-42+174 a grass strip stood
at its profile west of 174 E and at the elevation data east of it, 13 m
apart. And each tile knows only the pieces of an OSM runway near its own
area (Salzburg, Anchorage)."""
from types import SimpleNamespace

import numpy
import pytest
from rtree import index
from shapely import geometry

import O4_Airport_Utils as APT
import O4_DEM_Utils as DEM
import O4_Vector_Utils as VECT

SCALX = 0.75


@pytest.fixture(autouse=True)
def _scalx(monkeypatch):
    monkeypatch.setattr(VECT, "scalx", SCALX)


class _Flat:
    step_deg = 1 / 3600

    def __init__(self, z):
        self.z = z

    def alt(self, node):
        return self.z

    def alt_vec(self, pts):
        return numpy.full(len(pts), float(self.z))


def _fits(start, end, z, width=40):
    line = geometry.LineString([(start[0] * SCALX, start[1]),
                                (end[0] * SCALX, end[1])])
    idx = index.Index()
    idx.insert(0, line.bounds)
    return (idx, {0: (line, numpy.array([z]), width)})


@pytest.mark.parametrize("node, start, end", [
    ((1.0, 0.5), (0.995, 0.5), (1.005, 0.5)),
    ((0.0, 0.5), (-0.005, 0.5), (0.005, 0.5)),
    ((0.5, 1.0), (0.5, 0.995), (0.5, 1.005)),
    ((0.5, 0.0), (0.5, -0.005), (0.5, 0.005)),
])
def test_every_edge_follows_the_same_rule(node, start, end):
    (idx, fits) = _fits(start, end, 50.0)
    dem = _Flat(20.0)
    assert VECT.weighted_alt(node, idx, fits, dem, only={0}) == 20
    assert VECT.weighted_alt(node, idx, fits, dem, only={0},
                             shared={0}) == pytest.approx(50)


def test_inside_the_tile_nothing_changes():
    (idx, fits) = _fits((0.99, 0.5), (1.005, 0.5), 50.0)
    # 0.999 * 0.75: far from the edge, whatever the scale
    assert VECT.weighted_alt((0.999, 0.5), idx, fits,
                             _Flat(20.0)) == pytest.approx(50)


def _ramped(shared):
    n = 1001
    dem = SimpleNamespace(x0=0.0, x1=1.0, y0=0.0, y1=1.0,
                          alt_dem=numpy.full((n, n), 20.0))
    APT.ramp_dem_to_runways(
        dem, [((0.99, 0.5), (1.01, 0.5), 60, numpy.array([50.0]))],
        shared=shared)
    return dem.alt_dem[500]


def test_the_ramp_reaches_the_edge_for_a_shared_runway_only():
    assert _ramped({0})[-1] == pytest.approx(50)
    assert _ramped(())[-1] == pytest.approx(20)
    assert _ramped(())[-3] == pytest.approx(50)
    assert numpy.array_equal(_ramped({0})[:-2], _ramped(())[:-2])


def _airport(start, end, width=45):
    return {"X": {"runway": (None, [], [
        (None, numpy.array(start), numpy.array(end), width)])}}


def _both(monkeypatch, west, east, built=lambda lat, lon: True):
    """border_runways in tile (47, 12) and in (47, 13), each reading the
    other's runways; west and east: (start, end) in absolute degrees."""
    def rel(r, lon):
        return [numpy.array(p) - (lon, 47) for p in r]

    runs = {12: west, 13: east}
    monkeypatch.setattr(
        APT, "_neighbour_runways",
        lambda tile, i, j: None if runs[tile.lon + i] is None else [
            (*rel(runs[tile.lon + i], tile.lon), 45)])
    out = []
    for lon in (12, 13):
        alt_at = DEM.AreaAltitudes(None, 47, lon, lambda a, b: None)
        alt_at.dems = {(i, 0): _Flat(400 + 10 * (lon + i))
                       for i in (-1, 0, 1)}
        got = APT.border_runways(
            SimpleNamespace(lat=47, lon=lon),
            _airport(*rel(runs[lon] or west, lon)), built, alt_at)
        out.append({k: (v[0] + (lon, 47), v[1] + (lon, 47), v[2], v[3])
                    for (k, v) in got.items()})
    return out


def test_pieces_give_one_centerline_in_both_tiles(monkeypatch):
    # Salzburg: each tile lacks the piece at the far end; other direction
    whole = numpy.array([[12.995, 47.808], [13.012, 47.782]])

    def at(s):
        return tuple(whole[0] + s * (whole[1] - whole[0]))

    (a, b) = _both(monkeypatch, (at(0), at(0.9)), (at(1), at(0.1)))
    (ra, rb) = (a[("X", 0)], b[("X", 0)])
    for (p, q) in ((ra[0], rb[0]), (ra[1], rb[1])):
        assert p == pytest.approx(q, abs=2e-7)
    assert ra[0] == pytest.approx(whole[0], abs=2e-7)
    assert ra[1] == pytest.approx(whole[1], abs=2e-7)
    # and the same elevation under it: the profiles are equal
    fits = []
    for (r, lon) in ((ra, 12), (rb, 13)):
        way = numpy.vstack((r[0] - (lon, 47), r[1] - (lon, 47)))
        fits.append(VECT.runway_profile_fit(way, 100, r[3])[1])
    assert fits[0][1] == pytest.approx(fits[1][1], abs=0.01)
    assert ra[3].step_deg == rb[3].step_deg == 1 / 3600


def test_a_runway_the_neighbour_lacks_is_not_shared(monkeypatch):
    r = ((12.995, 47.5), (13.005, 47.5))
    parallel = ((12.995, 47.502), (13.005, 47.502))
    assert _both(monkeypatch, r, None)[0] == {}
    assert _both(monkeypatch, r, parallel) == [{}, {}]


def test_nor_with_a_tile_that_is_not_built(monkeypatch):
    r = ((12.995, 47.5), (13.005, 47.5))
    assert _both(monkeypatch, r, r, lambda lat, lon: False) == [{}, {}]


def test_elevation_missing_in_a_corner_tile_is_left_out():
    class _Half:
        step_deg = 1 / 3600

        def alt_vec(self, pts):
            z = 100 + 1000 * numpy.asarray(pts)[:, 0]
            z[numpy.asarray(pts)[:, 0] > 1] = numpy.nan
            return z

    way = numpy.array([[0.99, 0.5], [1.005, 0.5]])
    (_, fit) = VECT.runway_profile_fit(way, 100, _Half())
    assert VECT.profile_alt(fit, 0.5) == pytest.approx(1097.5, abs=0.1)
