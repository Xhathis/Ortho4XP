"""#166: runways are fitted to the DEM as read, not to the airport-smoothed one.

smooth_raster_over_airports (apt_smoothing_pix, 8 px: some 240 m at 1")
runs before the runway fits. It turns a building's spike, which the robust
fit rejects, into a broad bump that it cannot reject and that its noise test
takes for terrain: YSSY 07/25 got a 9 m V from the terminals.
"""
import numpy
import pytest
from shapely import geometry

import O4_Airport_Utils as APT
import O4_DEM_Utils as DEM
import O4_Geo_Utils as GEO
import O4_Vector_Utils as VECT


def _dem(n=101):
    # A DEM without reading a file: what __init__ sets for a single source
    dem = object.__new__(DEM.DEM)
    dem.x0, dem.x1, dem.y0, dem.y1 = 0.0, 1.0, 0.0, 1.0
    dem.nxdem = dem.nydem = n
    dem.nodata = -32768
    dem.alt_dem = numpy.zeros((n, n), dtype=numpy.float32)
    dem.alt = dem.alt_nostrict
    dem.alt_vec = dem.alt_vec_nostrict
    return dem


def test_snapshot_keeps_the_values_it_was_taken_with():
    dem = _dem()
    dem.alt_dem[:] = 5
    snap = dem.snapshot()
    dem.alt_dem[:] = 9
    pts = numpy.array([[0.5, 0.5], [0.25, 0.75]])
    assert snap.alt_vec(pts) == pytest.approx([5, 5])
    assert snap.alt((0.5, 0.5)) == pytest.approx(5)
    assert dem.alt_vec(pts) == pytest.approx([9, 9])


class _Tile:
    def __init__(self, pix):
        self.dem = _dem()
        self.apt_smoothing_pix = pix


def _airport():
    empty = geometry.Polygon()
    return {"X": {
        "boundary": geometry.box(0.4, 0.4, 0.6, 0.6), "runway": [empty],
        "hangar": empty, "taxiway": [empty], "apron": [empty],
    }}


def test_smoothing_returns_the_dem_as_it_was(monkeypatch):
    monkeypatch.setattr(
        DEM, "smoothen",
        lambda arr, pix, im, preserve_boundary=False: numpy.ones_like(arr),
    )
    monkeypatch.setattr(APT.FNAMES, "alt_file", lambda tile: "unused")
    monkeypatch.setattr(DEM.DEM, "write_to_file", lambda self, path: None)
    tile = _Tile(2)
    fit_dem = APT.smooth_raster_over_airports(tile, _airport())
    assert fit_dem is not tile.dem
    assert tile.dem.alt((0.5, 0.5)) == pytest.approx(1)  # smoothed
    assert fit_dem.alt((0.5, 0.5)) == pytest.approx(0)   # as read


def test_no_smoothing_no_copy(monkeypatch):
    monkeypatch.setattr(APT.FNAMES, "alt_file", lambda tile: "unused")
    monkeypatch.setattr(DEM.DEM, "write_to_file", lambda self, path: None)
    tile = _Tile(0)
    assert APT.smooth_raster_over_airports(tile, _airport()) is tile.dem


@pytest.mark.parametrize("seed", range(6))
def test_terminals_on_a_dsm_do_not_bend_the_runway(monkeypatch, seed):
    # 2.5 km at 4 m on 30 m DSM pixels (noise 2 m); terminals, 8-20 m high,
    # on 60 % of the pixels of the last 35 %. Fitted as read: straight and
    # within 4 m. Smoothed as the airports are (17 px box), the same data
    # gives 8-11 m of rise toward the terminals, bent at most seeds.
    monkeypatch.setattr(VECT, "scalx", 1)
    rng = numpy.random.default_rng(seed)
    (length, px) = (2500.0, 30.0)
    n = int(length / px) + 40
    x = (numpy.arange(n) - 20) * px
    g = 4 + rng.normal(0, 2.0, n)
    bld = (x > 0.65 * length) & (rng.random(n) < 0.6)
    g[bld] += rng.uniform(8, 20, bld.sum())
    smoothed = numpy.convolve(
        numpy.pad(g, 8, mode="edge"), numpy.ones(17) / 17, "valid")

    class _Line:
        def __init__(self, a):
            self.a = a

        def alt_vec(self, p):
            return numpy.interp(
                (numpy.asarray(p)[:, 0] - 0.1) * GEO.lat_to_m, x, self.a)
    way = numpy.array([[0.1, 0.5], [0.1 + length / GEO.lat_to_m, 0.5]])
    (_, (t, z)) = VECT.runway_profile_fit(way, 357, _Line(g))
    assert numpy.max(numpy.abs(numpy.diff(z, 2))) < 1e-9  # a line
    assert numpy.ptp(z) < 4
    (_, (t, z)) = VECT.runway_profile_fit(way, 357, _Line(smoothed))
    assert numpy.ptp(z) > 8


# ---- shapes need enough of the DEM's own samples ---------------------------

class _Grid:
    """Elevation as a function of metres east of lon0, on a DEM of
    step_deg spacing."""

    def __init__(self, f, step_deg, lon0=0.1):
        self.f, self.step_deg, self.lon0 = f, step_deg, lon0

    def alt_vec(self, pts):
        return self.f((numpy.asarray(pts)[:, 0] - self.lon0) * GEO.lat_to_m)


def _fit(f, length, step_deg, steps=100):
    way = numpy.array([[0.1, 0.5], [0.1 + length / GEO.lat_to_m, 0.5]])
    (_, (t, z)) = VECT.runway_profile_fit(way, steps, _Grid(f, step_deg))
    return t * length, z


def test_a_short_strip_on_3s_data_stays_a_line(monkeypatch):
    # TNCS: 400 m, a sea cliff at one end blurred over 130 m (1.4 samples
    # of 3" data), flat after. 4.4 samples cannot tell a knee.
    monkeypatch.setattr(VECT, "scalx", 1)

    def saba(d):
        return 18 + numpy.minimum(d, 130) / 130 * 19 + 0.007 * d
    (d, z) = _fit(saba, 401, 1 / 1200)
    assert numpy.max(numpy.abs(numpy.diff(z, 2))) < 1e-9
    # On 1" data the same profile is 13 samples: the knee is resolved
    (d, z) = _fit(saba, 401, 1 / 3600)
    assert numpy.max(numpy.abs(numpy.diff(z, 2))) > 1e-6


def test_courchevel_keeps_its_knee_on_1s_data(monkeypatch):
    monkeypatch.setattr(VECT, "scalx", 1)
    (d, z) = _fit(lambda d: 2006 - 0.185 * numpy.maximum(d - 110, 0),
                  537, 1 / 3600)
    assert abs(z[0] - 2006) < 0.5
    assert numpy.abs(z - (2006 - 0.185 * numpy.maximum(d - 110, 0)))[
        (d < 20) | (d > 200)].max() < 0.5


def test_no_knee_break_within_3_samples_of_an_end(monkeypatch):
    # 1 km on 3" data: a break 150 m from the start is 1.6 samples in
    monkeypatch.setattr(VECT, "scalx", 1)
    f = lambda d: 100 + 0.05 * numpy.maximum(150 - d, 0)  # noqa: E731
    (d, z) = _fit(f, 1000, 1 / 1200)
    g = numpy.diff(z) / numpy.diff(d)
    # Not the 5 % then flat of the data at the first 150 m
    assert numpy.max(numpy.abs(g[d[1:] < 150])) < 0.04


@pytest.mark.parametrize("n, step", [(1201, 1 / 1200), (3601, 1 / 3600)])
def test_the_dem_knows_its_own_spacing(tmp_path, n, step):
    path = tmp_path / "N17W064.hgt"
    numpy.full((n, n), 30, dtype=">i2").tofile(path)
    assert DEM.hgt_samples(str(path)) == n
    dem = DEM.DEM(17, -64, str(path))
    assert dem.nxdem == 3601  # 3" is upsampled when read
    assert dem.step_deg == pytest.approx(step)
    assert dem.snapshot().step_deg == pytest.approx(step)


def test_hgt_samples_of_other_files(tmp_path):
    assert DEM.hgt_samples("") == 0
    assert DEM.hgt_samples(str(tmp_path / "none.hgt")) == 0
    tif = tmp_path / "x.tif"
    tif.write_bytes(b"0" * 8)
    assert DEM.hgt_samples(str(tif)) == 0
