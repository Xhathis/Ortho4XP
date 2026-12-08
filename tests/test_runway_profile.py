"""#166: a runway's elevation is a straight line, one gentle vertical curve,
or two grades (a knee, as Courchevel).

The degree-7 fit along the centerline followed the DEM's humps (8.1 m at
YSSY, 5.7 m at CYLW), and a taxiway crossing pulled the runway's edge.
"""
import numpy
from types import SimpleNamespace
import pytest
from rtree import index

import O4_Geo_Utils as GEO
import O4_Vector_Utils as VECT


class _Dem:
    """Elevation as a function of the distance in metres east of lon0."""

    def __init__(self, f, lon0=0.1):
        self.f, self.lon0 = f, lon0

    def alt_vec(self, pts):
        pts = numpy.asarray(pts)
        return self.f((pts[:, 0] - self.lon0) * GEO.lat_to_m)

    def alt(self, node):
        return float(self.alt_vec(numpy.array([node]))[0])


@pytest.fixture(autouse=True)
def _scalx(monkeypatch):
    monkeypatch.setattr(VECT, "scalx", 1)


def _runway(length_m, lon0=0.1, lat=0.5):
    return numpy.array([[lon0, lat], [lon0 + length_m / GEO.lat_to_m, lat]])


def _profile(fit, length_m, n=301):
    s = numpy.linspace(0, 1, n)
    return s * length_m, VECT.profile_alt(fit, s)


def _second_diffs(fit):
    # Of the profile table (uniform abscissa): 0 for a line, constant 2a
    # dt**2 for a parabola a s**2 + ...
    return numpy.diff(fit[1], 2)


def test_humps_of_the_dem_are_not_followed():
    # 1 % slope plus 4 m humps every 800 m on a 3 km runway
    dem = _Dem(lambda d: 100 + 0.01 * d + 4 * numpy.sin(2 * numpy.pi * d / 800))
    (_, fit) = VECT.runway_profile_fit(_runway(3000), 428, dem)
    d, z = _profile(fit, 3000)
    # Within the humps' partial period of the trend, and no bump left: its
    # second difference is that of a parabola, the same everywhere
    assert numpy.max(numpy.abs(z - (100 + 0.01 * d))) < 1.5
    assert numpy.ptp(_second_diffs(fit)) < 1e-9
    # The old fit kept metres of them
    (_, old) = VECT.least_square_fit_altitude_along_way(
        _runway(3000), 428, dem, weights=True)
    d, z_old = _profile(old, 3000)
    assert numpy.max(numpy.abs(z_old - z)) > 2


def test_a_real_vertical_curve_is_kept():
    # Crest with a 300 km radius, 1 % slope change: allowed, so followed
    dem = _Dem(lambda d: 200 - (d - 1500) ** 2 / (2 * 300000))
    (_, fit) = VECT.runway_profile_fit(_runway(3000), 428, dem)
    d, z = _profile(fit, 3000)
    assert numpy.max(numpy.abs(z - dem.f(d))) < 0.05


def test_curvature_is_capped():
    # A 150 km radius bowl on a 3 km runway (2 % slope change): capped to
    # ICAO's 1.5 % slope change, which is tighter than the 30 km radius
    dem = _Dem(lambda d: 50 + (d - 1500) ** 2 / (2 * 150000))
    (_, fit) = VECT.runway_profile_fit(_runway(3000), 428, dem)
    # A parabola or a knee: either way 1.5 % at most from end to end
    d, z = _profile(fit, 3000)
    g = numpy.diff(z) / numpy.diff(d)
    assert 0.005 < numpy.ptp(g) <= 0.015 + 1e-6
    assert VECT.runway_max_curve_coef(3000) == pytest.approx(22.5)
    assert VECT.runway_max_curve_coef(1500) == pytest.approx(11.25)
    # Short strips: the radius only (ICAO code 1-2, 7.5 km)
    assert VECT.runway_max_curve_coef(1000) == pytest.approx(1000**2 / 15000)


def test_trees_at_one_end_do_not_tilt_it():
    # Flat at 10 m, the last 300 m of DEM read 25 m higher (forest canopy)
    dem = _Dem(lambda d: numpy.where(d > 2700, 35.0, 10.0))
    (_, fit) = VECT.runway_profile_fit(_runway(3000), 428, dem)
    d, z = _profile(fit, 3000)
    assert numpy.max(numpy.abs(z - 10)) < 0.1


def test_a_steep_strip_keeps_its_slope():
    # Lukla-like: 12 % over 530 m, buildings 8 m high along 60 m of it
    dem = _Dem(lambda d: 2800 + 0.12 * d + numpy.where(
        (d > 100) & (d < 160), 8.0, 0.0))
    (_, fit) = VECT.runway_profile_fit(_runway(530), 100, dem)
    d, z = _profile(fit, 530)
    assert numpy.max(numpy.abs(z - (2800 + 0.12 * d))) < 0.1


def test_runway_nodes_take_runway_fits_only():
    rwy = _runway(2000)
    twy = numpy.array([[0.105, 0.49], [0.105, 0.51]])  # crosses it
    dem = _Dem(lambda d: 0 * d + 100)
    alt_idx = index.Index()
    alt_dico = {}
    for (i, (way, alt, width)) in enumerate(((rwy, 100.0, 45), (twy, 108.0, 15))):
        line = VECT.geometry.LineString(way)
        alt_idx.insert(i, line.bounds)
        alt_dico[i] = (line, numpy.array([alt]), width)
    node = (0.105, 0.5)
    assert VECT.weighted_alt(node, alt_idx, alt_dico, dem) > 103
    assert VECT.weighted_alt(node, alt_idx, alt_dico, dem,
                             only={0}) == pytest.approx(100)


def test_city_noise_with_buildings_at_both_ends_stays_straight():
    # YSSY 07/25: flat at 4 m, DEM noise of +-4 m, hangars 15-25 m high on
    # the first and last 300 m. A parabola fits them as a 15 m bowl.
    rng = numpy.random.default_rng(166)
    noise = rng.normal(0, 4, 100000)

    def f(d):
        d = numpy.asarray(d)
        z = 4 + noise[(d * 7).astype(int) % len(noise)]
        return z + numpy.where((d < 300) | (d > 2232), 20.0, 0.0)
    (_, fit) = VECT.runway_profile_fit(_runway(2532), 361, _Dem(f))
    d, z = _profile(fit, 2532)
    assert numpy.max(numpy.abs(_second_diffs(fit))) < 1e-9  # a line
    assert numpy.max(numpy.abs(z - 4)) < 1.5



def test_a_knee_is_kept():
    # Courchevel: a flat platform for 110 m, then 18.5 % down (537 m)
    dem = _Dem(lambda d: 2006 - 0.185 * numpy.maximum(d - 110, 0))
    (_, fit) = VECT.runway_profile_fit(_runway(537), 100, dem)
    d, z = _profile(fit, 537)
    assert abs(z[0] - 2006) < 0.5 and abs(z[-1] - dem.f(537)) < 0.5
    # Rounded at the break by a vertical curve (here 30 % of the length,
    # 161 m): at most dg * T / 8 = 3.7 m inside the corner, nowhere else
    dev = numpy.abs(z - dem.f(d))
    assert dev.max() < 3.8
    assert dev[(d < 20) | (d > 200)].max() < 0.5


def test_a_long_runway_knee_changes_slope_by_1_5_percent_at_most():
    # 3 km: flat, then 4 % from 1.5 km (a long runway may not, ICAO)
    dem = _Dem(lambda d: 100 + 0.04 * numpy.maximum(d - 1500, 0))
    (_, fit) = VECT.runway_profile_fit(_runway(3000), 428, dem)
    d, z = _profile(fit, 3000)
    g = numpy.diff(z) / numpy.diff(d)
    assert numpy.ptp(g) <= 0.015 + 1e-6


# ---- ramp_dem_to_runways ---------------------------------------------------

import O4_Airport_Utils as APT  # noqa: E402


def _grid_dem(x0=0.38, y0=0.47, size=0.06, step_m=5.0):
    # A square part of the tile with samples every step_m (the code takes
    # any x0..x1, y0..y1: a tile's DEM, cut down for speed)
    n = int(size * GEO.lat_to_m / step_m) + 1
    return SimpleNamespace(alt_dem=numpy.zeros((n, n)), x0=x0, y0=y0,
                           x1=x0 + size, y1=y0 + size)


def _at(dem, x, y):
    (ny, nx) = dem.alt_dem.shape
    return dem.alt_dem[round((dem.y1 - y) / (dem.y1 - dem.y0) * (ny - 1)),
                       round((x - dem.x0) / (dem.x1 - dem.x0) * (nx - 1))]


def _east(x_m):
    return x_m / GEO.lat_to_m  # scalx is 1 here


def test_ramp_meets_the_runway_and_fades_out():
    dem = _grid_dem()
    start = numpy.array([0.4, 0.5])
    end = start + [_east(3000), 0]
    changed = APT.ramp_dem_to_runways(
        dem, [(start, end, 60.0, numpy.array([0.0, 0.0, 10.0]))])
    assert changed > 0
    mid = 0.4 + _east(1500)
    assert _at(dem, mid, 0.5) == pytest.approx(10)
    # 30 m half width + 50 m: halfway out the 100 m ramp (smoothstep 0.5)
    assert _at(dem, mid, 0.5 + _east(80)) == pytest.approx(5, abs=0.6)
    # past the ramp: the data
    assert _at(dem, mid, 0.5 + _east(200)) == 0
    # 50 m past the runway's end
    assert _at(dem, 0.4 + _east(3050), 0.5) == pytest.approx(5, abs=0.6)


def test_ramp_follows_the_profile_along_the_runway():
    dem = _grid_dem()
    start = numpy.array([0.4, 0.5])
    end = start + [_east(2000), 0]
    APT.ramp_dem_to_runways(
        dem, [(start, end, 45.0, numpy.array([0.0, 20.0, 100.0]))])
    assert _at(dem, 0.4, 0.5) == pytest.approx(100, abs=0.2)
    assert _at(dem, 0.4 + _east(1000), 0.5) == pytest.approx(110, abs=0.2)
    assert _at(dem, 0.4 + _east(2000), 0.5) == pytest.approx(120, abs=0.2)


def test_no_ramp_at_the_tile_edge():
    dem = _grid_dem(x0=0.0)
    start = numpy.array([0.0, 0.5])
    end = numpy.array([_east(2000), 0.5])
    APT.ramp_dem_to_runways(
        dem, [(start, end, 45.0, numpy.array([0.0, 0.0, 10.0]))])
    assert _at(dem, 0.0, 0.5) == 0  # the neighbour tile has the data
    assert _at(dem, _east(1000), 0.5) == pytest.approx(10)


def test_crossing_runways_average_where_they_overlap():
    dem = _grid_dem(x0=0.47, y0=0.47)
    c = numpy.array([0.5, 0.5])
    a = (c - [_east(1000), 0], c + [_east(1000), 0], 45.0,
         numpy.array([0.0, 0.0, 10.0]))
    b = (c - [0, _east(1000)], c + [0, _east(1000)], 45.0,
         numpy.array([0.0, 0.0, 12.0]))
    APT.ramp_dem_to_runways(dem, [a, b])
    assert _at(dem, 0.5, 0.5) == pytest.approx(11)
    assert _at(dem, 0.5 + _east(600), 0.5) == pytest.approx(10)
