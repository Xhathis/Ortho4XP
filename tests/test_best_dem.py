"""The best terrain model per tile (#186): national lidar/IFSAR models,
ArcticDEM, then Viewfinder, each filling only the gaps of those before
it, with the step between them faded into the gap."""
import os
import types

import numpy
from osgeo import gdal, osr
import pytest

import O4_ArcticDEM as ARCTIC
import O4_Best_DEM as BEST
import O4_DEM_Utils as DEM
import O4_File_Names as FNAMES

gdal.UseExceptions()
LAT, LON = 61, 6
N = 101
LONG_NAME = DEM.available_sources[DEM.available_sources.index("Best") + 1]


def _tif(path, array, bounds):
    ny, nx = array.shape
    ds = gdal.GetDriverByName("GTiff").Create(
        str(path), nx, ny, 1, gdal.GDT_Float32)
    ds.SetGeoTransform((bounds[0], (bounds[2] - bounds[0]) / nx, 0,
                        bounds[3], 0, -(bounds[3] - bounds[1]) / ny))
    srs = osr.SpatialReference()
    srs.ImportFromEPSG(4326)
    ds.SetProjection(srs.ExportToWkt())
    ds.GetRasterBand(1).SetNoDataValue(-32768)
    ds.GetRasterBand(1).WriteArray(array)
    ds = None


@pytest.fixture
def world(tmp_path, monkeypatch):
    """A 101 x 101 grid; an HGT-like raster of 50 m (sea, 0 m, in the
    south-west corner)."""
    monkeypatch.setattr(FNAMES, "Elevation_dir", str(tmp_path / "Elevation_data"))
    monkeypatch.setattr(ARCTIC, "tile_grid", lambda lat: (N, N))
    hgt = tmp_path / "view.tif"
    a = numpy.full((N, N), 50.0, dtype=numpy.float32)
    a[80:, :20] = 0
    _tif(hgt, a, (LON - 0.005, LAT - 0.005, LON + 1.005, LAT + 1.005))
    return str(hgt)


def _source(values):
    """A reader that returns a copy of values (None: no data)."""
    def read(lat, lon, bounds, nx, ny, view, session, **kw):
        return None if values is None else numpy.array(values, numpy.float32)
    return read


def test_sources_for():
    assert BEST.sources_for(61, 6) == ["Kartverket"]
    assert BEST.sources_for(61, -150) == ["USGS"]
    assert BEST.sources_for(60, -141) == ["USGS"]
    assert BEST.sources_for(64, -52) == ["ArcticDEM"]
    assert BEST.sources_for(58, -66) == []  # MRDEM is not in ORDER
    assert BEST.sources_for(46, 7) == []
    assert BEST.sources_for(-50, -72) == []


def test_source_listed():
    assert "Best" in DEM.available_sources[0::2]


def test_fill_keeps_hi_and_meets_it_at_the_gap():
    hi = numpy.full((60, 200), 100.0, numpy.float32)
    hi[:, 100:] = numpy.nan
    lo = numpy.full((60, 200), 90.0, numpy.float32)
    lo[:, 190:] = 0.0  # sea
    out = BEST.fill(hi, lo, 30.0)  # 300 m = 10 samples, r = 12
    assert (out[:, :100] == 100).all()
    assert abs(out[30, 100] - 100) < 6       # no wall at the edge
    assert abs(out[30, 160] - 90) < 0.5      # lo far into the gap
    assert (out[:, 190:] == 0).all()         # sea left as it is
    assert numpy.all(numpy.diff(out[30, 100:190]) <= 0.01)  # a ramp


def test_fill_without_gap_returns_hi():
    hi = numpy.ones((5, 5), numpy.float32)
    assert BEST.fill(hi, numpy.zeros((5, 5), numpy.float32), 10) is hi


def test_make_tile_layers_sources(world, monkeypatch):
    west = numpy.full((N, N), numpy.nan, numpy.float32)
    west[:, :50] = 100.0
    monkeypatch.setattr(BEST, "READERS", {
        "Kartverket": _source(west),
        "USGS": _source(numpy.full((N, N), 80.0)),
        "MRDEM": _source(None), "ArcticDEM": _source(None)})
    monkeypatch.setattr(BEST, "sources_for", lambda lat, lon: ["Kartverket", "USGS"])
    assert BEST.make_tile(LAT, LON, world) == BEST.OK
    a = gdal.Open(BEST.tile_file(LAT, LON)).ReadAsArray()
    assert (a[:, :50] == 100).all()
    assert a[50, 99] == pytest.approx(80, abs=0.5)
    assert 80 < a[50, 50] <= 100


def test_viewfinder_fills_the_rest(world, monkeypatch):
    west = numpy.full((N, N), numpy.nan, numpy.float32)
    west[:, :50] = 100.0
    monkeypatch.setattr(BEST, "READERS", {"Kartverket": _source(west)})
    monkeypatch.setattr(BEST, "sources_for", lambda lat, lon: ["Kartverket"])
    assert BEST.make_tile(LAT, LON, world) == BEST.OK
    a = gdal.Open(BEST.tile_file(LAT, LON)).ReadAsArray()
    assert a[50, 99] == pytest.approx(50, abs=0.5)
    assert (a[85:, 60:] > 0).all() and (a[95:, 95:] == pytest.approx(50, abs=0.5))


def test_no_coverage_is_remembered(world, monkeypatch):
    monkeypatch.setattr(BEST, "READERS", {"Kartverket": _source(None)})
    monkeypatch.setattr(BEST, "sources_for", lambda lat, lon: ["Kartverket"])
    assert BEST.ensure(LAT, LON, world) == BEST.NO_COVERAGE
    assert os.path.isfile(BEST.no_coverage_file(LAT, LON))
    assert not os.path.isfile(BEST.tile_file(LAT, LON))
    # the marker is enough the next time: no reader is asked
    monkeypatch.setattr(BEST, "READERS", {})
    assert BEST.ensure(LAT, LON, world) == BEST.NO_COVERAGE


def test_too_little_coverage_is_skipped(world, monkeypatch):
    speck = numpy.full((N, N), numpy.nan, numpy.float32)
    speck[0, 0] = 1.0
    monkeypatch.setattr(BEST, "READERS", {"Kartverket": _source(speck)})
    monkeypatch.setattr(BEST, "sources_for", lambda lat, lon: ["Kartverket"])
    assert BEST.make_tile(LAT, LON, world) == BEST.NO_COVERAGE


def test_failure(world, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("Kartverket WCS: HTTP 504")
    monkeypatch.setattr(BEST, "READERS", {"Kartverket": boom})
    monkeypatch.setattr(BEST, "sources_for", lambda lat, lon: ["Kartverket"])
    assert BEST.ensure(LAT, LON, world) == BEST.FAILED
    assert not os.path.isfile(BEST.no_coverage_file(LAT, LON))


def test_info_only_never_downloads(world, monkeypatch):
    monkeypatch.setattr(BEST, "READERS", {})
    assert BEST.ensure(LAT, LON, world, info_only=True) == BEST.NO_COVERAGE


def _tif_bytes(array, bounds=(0, 0, 1, 1)):
    path = "/vsimem/test_nhm.tif"
    _tif(path, numpy.asarray(array, numpy.float32), bounds)
    f = gdal.VSIFOpenL(path, "rb")
    gdal.VSIFSeekL(f, 0, 2)
    size = gdal.VSIFTellL(f)
    gdal.VSIFSeekL(f, 0, 0)
    data = gdal.VSIFReadL(1, size, f)
    gdal.VSIFCloseL(f)
    gdal.Unlink(path)
    return bytes(data)


def _shape(px):
    """(rows, columns) of a WCS answer of px (a size or (width, height))."""
    (w, h) = px if isinstance(px, tuple) else (px, px)
    return (h, w)


def test_kartverket_outside_norway(monkeypatch):
    """Outside Norway the WCS answers 0: the probes on the HGT's land
    find nothing, no piece is fetched."""
    asked = []

    def chunk(b, px, session):
        asked.append(px)
        return _tif_bytes(numpy.zeros(_shape(px)))
    monkeypatch.setattr(BEST, "_nhm_chunk", chunk)
    view = numpy.full((N, N), 300.0, numpy.float32)
    b = (LON, LAT, LON + 1, LAT + 1)
    assert BEST._read_kartverket(LAT, LON, b, N, N, view, None) is None
    assert asked and all(px == 8 for px in asked)


def test_kartverket_zero_on_land_is_no_data(monkeypatch):
    def chunk(b, px, session):
        a = numpy.full(_shape(px), 400.0)
        if a.shape[0] > 8 and b[0] >= LON + 0.5:  # the east half: "outside Norway"
            a[:] = 0
        return _tif_bytes(a, b)
    monkeypatch.setattr(BEST, "_nhm_chunk", chunk)
    monkeypatch.setattr(BEST, "NHM_PX", 16)
    view = numpy.full((N, N), 300.0, numpy.float32)
    view[:, -5:] = 0.0  # sea in the HGT: NHM's 0 is sea there
    b = (LON, LAT, LON + 1, LAT + 1)
    a = BEST._read_kartverket(LAT, LON, b, N, N, view, None)
    assert a[50, 10] == pytest.approx(400)
    assert numpy.isnan(a[50, 70])
    assert a[50, -2] == 0
    # #230: the cells on the coverage edge average only NHM's heights
    row = a[50, :-5]
    assert numpy.allclose(row[numpy.isfinite(row)], 400)


def test_dem_reads_best(world, monkeypatch):
    monkeypatch.setattr(BEST, "READERS", {"Kartverket": _source(numpy.full((N, N), 123.0))})
    monkeypatch.setattr(BEST, "sources_for", lambda lat, lon: ["Kartverket"])
    hgt = FNAMES.elevation_data("View", LAT, LON)
    os.makedirs(os.path.dirname(hgt), exist_ok=True)
    numpy.full((3601, 3601), 50, dtype=">i2").tofile(hgt)
    # the reader warps the HGT: give make_tile the test raster instead
    real = BEST.make_tile
    monkeypatch.setattr(BEST, "make_tile", lambda lat, lon, h, session=None: real(lat, lon, world))
    dem = DEM.DEM(LAT, LON, LONG_NAME)
    assert dem.alt_dem.shape == (N, N)
    assert float(dem.alt_dem[50, 50]) == pytest.approx(123)


def test_dem_falls_back_to_viewfinder(world, monkeypatch):
    monkeypatch.setattr(BEST, "ensure", lambda *a, **k: BEST.NO_COVERAGE)
    called = []

    def combined(source, lat, lon, info_only, margin=True):
        called.append(source)
        return (4326, 0, 0, 1, 1, -32768, 3601, 3601,
                numpy.full((3601, 3601), 7.0, dtype=numpy.float32))
    monkeypatch.setattr(DEM, "build_combined_raster", combined)
    monkeypatch.setattr(DEM, "ensure_elevation", lambda *a, **k: 1)
    dem = DEM.DEM(LAT, LON, LONG_NAME)
    assert called == ["View"] and float(dem.alt_dem.max()) == 7.0


def test_dem_failure_raises(world, monkeypatch):
    monkeypatch.setattr(BEST, "ensure", lambda *a, **k: BEST.FAILED)
    monkeypatch.setattr(DEM, "ensure_elevation", lambda *a, **k: 1)
    with pytest.raises(DEM.DEMError):
        DEM.DEM(LAT, LON, LONG_NAME)


def _canada_east(country, bounds, nx, ny):
    """A border down the middle: the USA west, Canada east."""
    m = numpy.zeros((ny, nx), bool)
    m[:, : nx // 2] = True
    return m if country == "USA" else ~m


def test_usgs_not_used_in_another_country(world, monkeypatch):
    """USGS covers the whole tile; in Canada (the east half) Viewfinder
    (50 m) is used instead, raised near the border to meet USGS."""
    monkeypatch.setattr(BEST, "READERS", {"USGS": _source(numpy.full((N, N), 300.0))})
    monkeypatch.setattr(BEST, "sources_for", lambda lat, lon: ["USGS"])
    monkeypatch.setattr(BEST, "home_mask", _canada_east)
    assert BEST.make_tile(LAT, LON, world) == BEST.OK
    a = gdal.Open(BEST.tile_file(LAT, LON)).ReadAsArray()
    assert (a[:, :50] == 300).all()
    assert a[30, -1] == pytest.approx(50, abs=1)


def test_usgs_kept_outside_both_countries(world, monkeypatch):
    """The outlines leave out the sea and cut the coast: there USGS stays."""
    monkeypatch.setattr(BEST, "READERS", {"USGS": _source(numpy.full((N, N), 300.0))})
    monkeypatch.setattr(BEST, "sources_for", lambda lat, lon: ["USGS"])
    monkeypatch.setattr(BEST, "home_mask", lambda c, b, nx, ny: numpy.zeros((ny, nx), bool))
    assert BEST.make_tile(LAT, LON, world) == BEST.OK
    assert (gdal.Open(BEST.tile_file(LAT, LON)).ReadAsArray() == 300).all()


def test_home_mask_real_borders():
    # +60-141 lies east of 141 W: Canada; +60-142 west of it: the USA
    b = (-141.5, 60, -140.5, 61)
    usa = BEST.home_mask("USA", b, 100, 100)
    can = BEST.home_mask("CAN", b, 100, 100)
    assert usa[50, 10] and not usa[50, 90]
    assert can[50, 90] and not can[50, 10]
    # Victoria (48.43 N, 123.37 W) is in Canada, Port Angeles (48.1 N,
    # 123.4 W) in the USA
    b = (-123.5, 48.0, -123.3, 48.5)
    can = BEST.home_mask("CAN", b, 20, 50)
    usa = BEST.home_mask("USA", b, 20, 50)
    assert can[7, 13] and usa[40, 10]


def test_no_cliff_at_the_border(world, monkeypatch):
    """USGS 300 m, Viewfinder 50 m beyond the border: at the border
    Viewfinder's side is raised to meet USGS, fading into Canada (the step
    is measured on USGS's whole data)."""
    monkeypatch.setattr(BEST, "READERS", {"USGS": _source(numpy.full((N, N), 300.0))})
    monkeypatch.setattr(BEST, "sources_for", lambda lat, lon: ["USGS"])
    monkeypatch.setattr(BEST, "home_mask", _canada_east)
    assert BEST.make_tile(LAT, LON, world) == BEST.OK
    a = gdal.Open(BEST.tile_file(LAT, LON)).ReadAsArray()
    assert numpy.abs(numpy.diff(a[30])).max() < 200


def test_arcticdem_failure_is_a_failure(world, monkeypatch):
    """A failed ArcticDEM download (PGC down) used to read as "no data":
    for a Greenland tile, ArcticDEM its only source, ensure() then wrote
    the permanent _Best.none marker and the tile stayed on Viewfinder for
    good (overnight review, 2026-12-13)."""
    monkeypatch.setattr(BEST, "sources_for", lambda lat, lon: ["ArcticDEM"])
    monkeypatch.setattr(ARCTIC, "ensure", lambda *a, **k: ARCTIC.FAILED)
    assert BEST.ensure(LAT, LON, world) == BEST.FAILED
    assert not os.path.isfile(BEST.no_coverage_file(LAT, LON))
    # where ArcticDEM really has no data, Viewfinder is the answer
    monkeypatch.setattr(ARCTIC, "ensure", lambda *a, **k: ARCTIC.NO_COVERAGE)
    assert BEST.ensure(LAT, LON, world) == BEST.NO_COVERAGE


class _Answers:
    """A session whose get answers 504 fails times, then a GeoTIFF."""

    def __init__(self, fails):
        self.fails = fails
        self.calls = 0

    def get(self, url, timeout=None):
        self.calls += 1

        class R:
            pass
        r = R()
        if self.calls <= self.fails:
            (r.status_code, r.content) = (504, b"<!doctype html>")
        else:
            (r.status_code, r.content) = (200, b"II*\x00rest")
        return r


def test_nhm_chunk_waits_out_an_outage_of_minutes(monkeypatch):
    # Kartverket answered 504 for over 5 minutes (2026-12-16): 5 tries
    # with 2.5 min of waits lost two tiles
    waits = []
    monkeypatch.setattr(BEST.time, "sleep", waits.append)
    s = _Answers(fails=7)
    assert BEST._nhm_chunk((6, 61, 6.125, 61.125), 8, s) == b"II*\x00rest"
    assert s.calls == 8 and sum(waits) >= 10 * 60


def test_nhm_chunk_gives_up_without_a_last_wait(monkeypatch):
    waits = []
    monkeypatch.setattr(BEST.time, "sleep", waits.append)
    s = _Answers(fails=100)
    with pytest.raises(RuntimeError, match="HTTP 504"):
        BEST._nhm_chunk((6, 61, 6.125, 61.125), 8, s)
    assert s.calls == BEST.NHM_TRIES and len(waits) == BEST.NHM_TRIES - 1


REFUSED = (b'<ServiceException code="InvalidParameterValue"> parameter BBOX '
           b'is invalid </ServiceException>')


def test_nhm_chunk_outside_the_service_is_no_outage(monkeypatch):
    # +60+004's south-west piece, refused each time (2026-12-30)
    waits = []
    monkeypatch.setattr(BEST.time, "sleep", waits.append)

    class S:
        calls = 0

        def get(self, url, timeout=None):
            self.calls += 1
            return types.SimpleNamespace(status_code=200, content=REFUSED)
    s = S()
    assert BEST._nhm_chunk((4, 60, 4.125, 60.125), 8, s) is None
    assert s.calls == 2 and not waits


def test_kartverket_piece_outside_the_service_is_sea_or_no_data(monkeypatch):
    def chunk(b, px, session):
        if b[0] < LON + 0.1 and b[1] < LAT + 0.1 and px != 8:
            return None
        return _tif_bytes(numpy.full(_shape(px), 400.0), b)
    monkeypatch.setattr(BEST, "_nhm_chunk", chunk)
    monkeypatch.setattr(BEST, "NHM_PX", 16)
    view = numpy.full((N, N), 300.0, numpy.float32)
    view[-5:, :5] = 0.0  # sea in the corner
    a = BEST._read_kartverket(LAT, LON, (LON, LAT, LON + 1, LAT + 1),
                              N, N, view, None)
    assert a[50, 50] == pytest.approx(400)
    assert a[-2, 2] == 0          # sea there
    assert numpy.isnan(a[-8, 8])  # land: the next source's


# --- #237: neighbours share their edge samples ------------------------------
def _terrain(lon, lat):
    """A hilly surface over all tiles: steep enough that half a cell's
    average differs from the whole cell's."""
    return (500 + 300 * numpy.sin(lon * 40) * numpy.cos(lat * 35)
            + 80 * numpy.sin(lon * 170 + lat * 90))


def _wcs(asked=None):
    """A WCS stand-in: _terrain at the pixel centres of the asked box."""
    def chunk(b, px, session):
        (h, w) = _shape(px)
        if asked is not None:
            asked.append((b, (w, h)))
        lon = b[0] + (numpy.arange(w) + 0.5) * (b[2] - b[0]) / w
        lat = b[3] - (numpy.arange(h) + 0.5) * (b[3] - b[1]) / h
        return _tif_bytes(_terrain(lon[None, :], lat[:, None]), b)
    return chunk


def test_nhm_pieces_reach_beyond_the_tile_on_the_source_grid(monkeypatch):
    monkeypatch.setattr(BEST, "NHM_PX", 16)
    monkeypatch.setattr(BEST, "NHM_MARGIN_PX", 4)
    pieces = BEST.nhm_pieces(LAT, LON)
    src = 1 / (16 * BEST.NHM_SPLIT)  # source pixel, deg
    m = 4 * src
    assert len(pieces) == BEST.NHM_SPLIT ** 2
    for (_, _, b, (w, h)) in pieces:
        # every piece on the same pixel size, its corners on the grid
        assert (b[2] - b[0]) / w == pytest.approx(src)
        assert (b[3] - b[1]) / h == pytest.approx(src)
        for v in b:
            assert (v / src) == pytest.approx(round(v / src), abs=1e-6)
    assert min(p[2][0] for p in pieces) == pytest.approx(LON - m)
    assert max(p[2][2] for p in pieces) == pytest.approx(LON + 1 + m)
    assert min(p[2][1] for p in pieces) == pytest.approx(LAT - m)
    assert max(p[2][3] for p in pieces) == pytest.approx(LAT + 1 + m)


@pytest.mark.parametrize("side", ["east", "north"])
def test_kartverket_neighbours_agree_on_their_edge(monkeypatch, side):
    """#237: ENRA's +66+014 and +66+015 Best files differed on 15.0 E by
    4.7 m at p99: each averaged only its own half of the edge cells."""
    monkeypatch.setattr(BEST, "_nhm_chunk", _wcs())
    monkeypatch.setattr(BEST, "NHM_PX", 32)
    (nx, ny) = (61, 61)
    view = numpy.full((ny, nx), 300.0, numpy.float32)
    (lat2, lon2) = (LAT, LON + 1) if side == "east" else (LAT + 1, LON)
    a = BEST._read_kartverket(LAT, LON, ARCTIC._bounds(LAT, LON, nx, ny),
                              nx, ny, view, None)
    b = BEST._read_kartverket(lat2, lon2, ARCTIC._bounds(lat2, lon2, nx, ny),
                              nx, ny, view, None)
    (ea, eb) = (a[:, -1], b[:, 0]) if side == "east" else (a[0, :], b[-1, :])
    assert numpy.isfinite(ea).all() and numpy.isfinite(eb).all()
    assert numpy.abs(ea - eb).max() < 1e-3


def test_old_best_file_is_made_again(world, monkeypatch):
    made = []
    real = BEST.make_tile

    def make(lat, lon, hgt, session=None):
        made.append((lat, lon))
        return real(lat, lon, hgt)
    monkeypatch.setattr(BEST, "READERS", {"Kartverket": _source(numpy.full((N, N), 123.0))})
    monkeypatch.setattr(BEST, "sources_for", lambda lat, lon: ["Kartverket"])
    monkeypatch.setattr(BEST, "make_tile", make)
    path = BEST.tile_file(LAT, LON)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    _tif(path, numpy.full((N, N), 7.0, numpy.float32),
         (LON, LAT, LON + 1, LAT + 1))  # a file of before #237: no tag
    assert BEST.file_rules(path) == 0
    assert BEST.ensure(LAT, LON, world, info_only=True) == BEST.OK
    assert made == []
    assert BEST.ensure(LAT, LON, world) == BEST.OK
    assert made == [(LAT, LON)]
    assert BEST.file_rules(path) == BEST.BEST_RULES
    assert gdal.Open(path).ReadAsArray()[50, 50] == pytest.approx(123)
    # made by today's rules: kept
    assert BEST.ensure(LAT, LON, world) == BEST.OK
    assert made == [(LAT, LON)]


def test_failed_hgt_download_stops_before_the_file_is_made(world, monkeypatch):
    # #247: the HGT fills the model's gaps; without it they stayed 0 m pits
    made = []
    monkeypatch.setattr(BEST, "ensure", lambda *a, **k: made.append(1))
    monkeypatch.setattr(DEM, "ensure_elevation", lambda *a, **k: 0)
    monkeypatch.setattr(DEM, "viewfinder_no_land", lambda lat, lon: False)
    with pytest.raises(DEM.DEMError, match="gaps"):
        DEM.DEM(LAT, LON, LONG_NAME)
    assert made == []
