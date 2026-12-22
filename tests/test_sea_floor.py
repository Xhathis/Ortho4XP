"""#206: the measured sea floor in the DSF's raster, and the fetch ratio."""
import os
import struct

import numpy
import pytest

import O4_DSF_Utils as DSF
import O4_File_Names as FNAMES
import O4_Overlay_Utils as OVL
import O4_Sea_Depth as DEPTH
import O4_Sea_Floor as SEAF
import O4_UI_Utils as UI


def _info(w, h, flags=5, bpp=2, scale=1.0, offset=0.0):
    return struct.pack("<BBHIIff", 1, bpp, flags, w, h, scale, offset)


def _atom(tag, payload):
    return tag + struct.pack("<I", 8 + len(payload)) + payload


def _dsf_bytes(elev, bathy, info):
    nmed = _atom(b"NMED", b"elevation\0sea_level\0")
    smed = _atom(
        b"SMED",
        _atom(b"IMED", info)
        + _atom(b"DMED", elev.astype(numpy.int16).tobytes())
        + _atom(b"IMED", info)
        + _atom(b"DMED", bathy.astype(numpy.int16).tobytes()),
    )
    return (b"XPLNEDSF" + struct.pack("<I", 1) + _atom(b"NFED", nmed)
            + smed + b"\0" * 16)


@pytest.fixture(autouse=True)
def quiet(monkeypatch):
    logged = []
    monkeypatch.setattr(UI, "lvprint", lambda level, *a: logged.append(
        " ".join(str(x) for x in a)))
    monkeypatch.setattr(UI, "vprint", lambda *a: None)
    monkeypatch.setattr(SEAF, "_failed", set())
    return logged


def test_laminar_raster_is_usable():
    assert SEAF.usable(SEAF.raster_info(_info(1201, 1201)))
    assert SEAF.raster_info(b"\0" * 19) is None
    assert not SEAF.usable(SEAF.raster_info(_info(1201, 1201, flags=4)))
    assert not SEAF.usable(SEAF.raster_info(_info(1201, 1201, flags=1)))
    assert not SEAF.usable(SEAF.raster_info(_info(1201, 1201, bpp=1)))
    assert not SEAF.usable(SEAF.raster_info(_info(1201, 1201, scale=0.5)))
    assert not SEAF.usable(None)


def test_emodnet_extent():
    assert SEAF.in_emodnet(66, 13)        # Ranfjord
    assert SEAF.in_emodnet(64, -52)       # Nuuk
    assert SEAF.in_emodnet(64, -71)       # reaches 70.5 W
    assert SEAF.in_emodnet(28, -16)       # the Canaries
    assert not SEAF.in_emodnet(18, -65)   # Virgin Islands: ETOPO's surveys
    assert not SEAF.in_emodnet(16, -62)   # Guadeloupe
    assert not SEAF.in_emodnet(26, -78)   # Abaco: ETOPO
    assert not SEAF.in_emodnet(-8, 72)    # Diego Garcia


def _survey_is(monkeypatch, grid_from_north):
    monkeypatch.setattr(SEAF, "survey",
                        lambda lat, lon, lats, lons: grid_from_north)


def test_sea_cells_take_the_survey(monkeypatch):
    elev = numpy.zeros((2, 3), numpy.int16)
    bathy = numpy.full((2, 3), -50, numpy.int16)
    elev[1, 2] = 100      # a lake up the hill
    bathy[1, 2] = 90
    bathy[0, 2] = 0       # land: floor = elevation
    # rows from the north: the north row is bathy's row 1
    survey = numpy.array([[-8.4, 3.0, -500.0],
                          [-0.2, -300.0, -12.0]], numpy.float32)
    _survey_is(monkeypatch, survey)
    out = SEAF.sea_floor(55, 12, elev, bathy)
    assert out.dtype == numpy.int16
    # south row (survey's last): -0.2 is no sea for the survey, -300 capped
    assert out[0].tolist() == [-50, -50, 0]
    # north row: -8.4 rounded; the survey's land keeps Laminar's ramp;
    # the lake keeps its floor
    assert out[1].tolist() == [-8, -50, 90]


def test_no_survey_keeps_the_raster(monkeypatch):
    bathy = numpy.full((2, 2), -50, numpy.int16)
    monkeypatch.setattr(SEAF, "survey", lambda *a: None)
    out = SEAF.sea_floor(55, 12, numpy.zeros((2, 2), numpy.int16), bathy)
    assert out is bathy


def test_nan_in_the_survey_keeps_the_raster(monkeypatch):
    bathy = numpy.full((2, 2), -50, numpy.int16)
    _survey_is(monkeypatch, numpy.array([[numpy.nan, -7.0]] * 2))
    out = SEAF.sea_floor(55, 12, numpy.zeros((2, 2), numpy.int16), bathy)
    assert out.tolist() == [[-50, -7]] * 2


def test_survey_fills_emodnet_gaps_from_etopo(monkeypatch):
    # EMODnet: one degree north up, 2 x 4 cells, NaN in the east half (a
    # point next to a NaN cell takes ETOPO's: bilinear needs both)
    em = numpy.array([[-5.0, -5.0, numpy.nan, numpy.nan]] * 2, numpy.float32)
    monkeypatch.setattr(SEAF, "_emodnet",
                        lambda lat, lon: (em, (12, 0.25, 0, 56, 0, -0.5)))
    et = numpy.full((4, 4), -900.0, numpy.float32)
    monkeypatch.setattr(DEPTH, "_grid",
                        lambda lat, lon, consequence="": (et, (11.5, 54.5,
                                                               13.5, 56.5)))
    out = SEAF.survey(55, 12, numpy.array([55.75, 55.25]),
                      numpy.array([12.25, 12.75]))
    assert out.tolist() == [[-5.0, -900.0], [-5.0, -900.0]]


def test_survey_without_emodnet_is_etopo(monkeypatch):
    monkeypatch.setattr(SEAF, "_emodnet", lambda lat, lon: None)
    et = numpy.full((4, 4), -20.0, numpy.float32)
    monkeypatch.setattr(DEPTH, "_grid",
                        lambda lat, lon, consequence="": (et, (-78.5, 25.5,
                                                               -76.5, 27.5)))
    out = SEAF.survey(26, -78, numpy.array([26.5]), numpy.array([-77.5]))
    assert out.tolist() == [[-20.0]]


def test_survey_without_either_fails(monkeypatch):
    # Laminar's floor beside the neighbours' ETOPO floor would be a step
    # at the tile border (2026-12-17 review)
    monkeypatch.setattr(SEAF, "_emodnet", lambda lat, lon: None)
    monkeypatch.setattr(DEPTH, "_grid", lambda lat, lon, consequence="": None)
    with pytest.raises(SEAF.SeaFloorError, match="ETOPO"):
        SEAF.survey(26, -78, numpy.array([26.5]), numpy.array([-77.5]))


def test_emodnet_gaps_without_etopo_fail(monkeypatch):
    em = numpy.array([[-5.0, numpy.nan]] * 2, numpy.float32)
    monkeypatch.setattr(SEAF, "_emodnet",
                        lambda lat, lon: (em, (12, 0.5, 0, 56, 0, -0.5)))
    monkeypatch.setattr(DEPTH, "_grid", lambda lat, lon, consequence="": None)
    with pytest.raises(SEAF.SeaFloorError):
        SEAF.survey(55, 12, numpy.array([55.75]), numpy.array([12.75]))


def test_inland_raster_asks_no_survey(monkeypatch):
    def asked(*a):
        raise AssertionError("survey asked for a raster without sea")
    monkeypatch.setattr(SEAF, "survey", asked)
    elev = numpy.full((2, 2), 300, numpy.int16)
    bathy = numpy.full((2, 2), 280, numpy.int16)  # a lake's floor
    assert SEAF.sea_floor(61, 9, elev, bathy) is bathy


def test_emodnet_failure_fails_the_tile_once_and_leaves_no_file(
        monkeypatch, quiet):
    # an ETOPO floor beside neighbours with EMODnet's would show as a step
    # along the tile border (2026-12-17 review): no DSF instead
    calls = []

    def fails(lat, lon, session=None):
        calls.append((lat, lon))
        os.makedirs(os.path.dirname(SEAF.emod_file(lat, lon)), exist_ok=True)
        open(SEAF.emod_file(lat, lon), "wb").write(b"cut")
        raise OSError("EMODnet answered 503 (text/html)")

    monkeypatch.setattr(SEAF, "_fetch_emodnet", fails)
    for _ in range(2):
        with pytest.raises(SEAF.SeaFloorError):
            SEAF._emodnet(66, 13)
    assert calls == [(66, 13)]
    assert len(quiet) == 1 and "503" in quiet[0] and "+66+013" in quiet[0]
    assert not os.path.exists(SEAF.emod_file(66, 13))


class _Answer:
    def __init__(self, status, content, ctype="image/tiff"):
        (self.status_code, self.content) = (status, content)
        self.headers = {"Content-Type": ctype}


class _Session:
    def __init__(self, answers):
        (self.answers, self.asked) = (list(answers), 0)

    def get(self, url, timeout=None, headers=None):
        self.asked += 1
        a = self.answers.pop(0)
        if isinstance(a, Exception):
            raise a
        return a


def test_emodnet_download_is_retried(monkeypatch, tmp_path):
    import requests
    monkeypatch.setattr(SEAF, "EMOD_WAIT", 0)
    monkeypatch.setattr(FNAMES, "Elevation_dir", str(tmp_path))
    translated = []
    monkeypatch.setattr(SEAF.gdal, "Translate",
                        lambda dst, src, **k: translated.append(
                            open(src, "rb").read()) or open(dst, "wb").write(
                            b"II*"))
    s = _Session([_Answer(503, b"<html>", "text/html"),
                  requests.ConnectionError("reset"),
                  _Answer(200, b"II*\0tiff")])
    assert SEAF._fetch_emodnet(66, 13, session=s)
    assert s.asked == 3 and translated == [b"II*\0tiff"]
    assert os.path.isfile(SEAF.emod_file(66, 13))


def test_emodnet_download_gives_up_after_its_tries(monkeypatch, tmp_path):
    monkeypatch.setattr(SEAF, "EMOD_WAIT", 0)
    monkeypatch.setattr(FNAMES, "Elevation_dir", str(tmp_path))
    s = _Session([_Answer(504, b"<html>", "text/html")] * SEAF.EMOD_TRIES)
    with pytest.raises(OSError, match="504"):
        SEAF._fetch_emodnet(66, 13, session=s)
    assert s.asked == SEAF.EMOD_TRIES
    assert not os.path.exists(SEAF.emod_file(66, 13))


def test_unreadable_kept_emodnet_file_is_fetched_again(monkeypatch, tmp_path):
    monkeypatch.setattr(FNAMES, "Elevation_dir", str(tmp_path))
    path = SEAF.emod_file(66, 13)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    open(path, "wb").write(b"cut")
    fetched = []

    def fetch(lat, lon, session=None):
        fetched.append(1)
        open(path, "wb").write(b"good")

    def read(p):
        if open(p, "rb").read() != b"good":
            raise RuntimeError("not a TIFF")
        return (numpy.zeros((2, 2), numpy.float32), (13, 1, 0, 67, 0, -1))

    monkeypatch.setattr(SEAF, "_fetch_emodnet", fetch)
    monkeypatch.setattr(SEAF, "_read_emodnet", read)
    (arr, gt) = SEAF._emodnet(66, 13)
    assert fetched == [1] and arr.shape == (2, 2)


def test_floor_without_survey_fails_once_and_keeps_the_raster(monkeypatch,
                                                              quiet):
    def no(*a):
        raise SEAF.SeaFloorError("no EMODnet depth for tile +66+013")
    monkeypatch.setattr(SEAF, "survey", no)
    floor = SEAF.Floor(66, 13)
    (elev, bathy) = (numpy.zeros((3, 3)), numpy.full((3, 3), -20))
    for _ in range(2):
        assert (floor.sea_floor(elev, bathy) == bathy).all()
    assert floor.failed
    assert len(quiet) == 1 and quiet[0].startswith("ERROR: sea_bathymetry")
    assert "+66+013" in quiet[0] and "not built" in quiet[0]


def test_outside_emodnet_asks_nothing(monkeypatch):
    monkeypatch.setattr(SEAF, "_fetch_emodnet",
                        lambda *a, **k: pytest.fail("asked"))
    assert SEAF._emodnet(26, -78) is None


def test_fetch_follows_the_depth():
    floor = SEAF.Floor(55, 12)
    assert floor.fetch(12.5, 55.5) == 1.0   # no rasters: as before
    elev = numpy.zeros((3, 3), numpy.int16)
    bathy = numpy.array([[-10, -10, -10], [-30, -30, -30],
                         [-200, -200, -200]], numpy.int16)  # rows from S
    floor.keep(elev, bathy)
    assert floor.fetch(12.0, 55.0) == pytest.approx(0.2)
    assert floor.fetch(12.3, 55.25) == pytest.approx(0.4)   # 20 m
    assert floor.fetch(12.0, 56.0) == 1.0                    # capped
    assert floor.fetch(11.0, 54.0) == pytest.approx(0.2)     # edge's


@pytest.fixture
def gs(tmp_path, monkeypatch):
    src = tmp_path / "Global Scenery"
    (src / "Earth nav data" / "+50+010").mkdir(parents=True)
    tmp = tmp_path / "tmp"
    tmp.mkdir()
    monkeypatch.setattr(OVL, "custom_overlay_src", str(src))
    monkeypatch.setattr(OVL, "custom_overlay_src_alternate", "")
    monkeypatch.setattr(FNAMES, "Tmp_dir", str(tmp))
    return src / "Earth nav data" / "+50+010" / "+55+012.dsf"


N = 8  # the reader takes a raster's data from atoms over 100 bytes


def _bathy_of(bDEMS):
    # the second DMED atom's data, rows from the south
    i = bDEMS.index(b"DMED", bDEMS.index(b"DMED") + 4)
    return numpy.frombuffer(bDEMS[i + 8:i + 8 + 2 * N * N],
                            numpy.int16).reshape(N, N)


def _rasters():
    elev = numpy.zeros((N, N), numpy.int16)
    bathy = numpy.full((N, N), -50, numpy.int16)
    elev[N - 1, N - 1] = bathy[N - 1, N - 1] = 40   # land in the NE
    return (elev, bathy)


def test_extract_puts_the_floor_in_the_dsf(gs, monkeypatch):
    (elev, bathy) = _rasters()
    gs.write_bytes(_dsf_bytes(elev, bathy, _info(N, N)))
    survey = numpy.full((N, N), -30.0)   # rows from the north
    survey[0, 0] = -6.0                  # NW
    survey[N - 1, 0] = -1.0              # SW
    _survey_is(monkeypatch, survey)
    floor = SEAF.Floor(55, 12)
    (bDEMN, bDEMS) = DSF.extract_elevation_and_bathymetry_data(55, 12, floor)
    out = _bathy_of(bDEMS)
    assert out[N - 1, 0] == -6 and out[1, 1] == -30
    assert out[0, 0] == -2                 # -1 m and the margin (elev - 2)
    assert out[N - 1, N - 1] == 38         # land, with the margin
    assert floor.depth[0, 0] == 2 and floor.depth[1, 1] == 30
    assert floor.depth[N - 1, N - 1] == 2


def test_extract_without_floor_is_unchanged(gs, monkeypatch):
    (elev, bathy) = _rasters()
    gs.write_bytes(_dsf_bytes(elev, bathy, _info(N, N)))
    _survey_is(monkeypatch, numpy.full((N, N), -6.0))
    (bDEMN, bDEMS) = DSF.extract_elevation_and_bathymetry_data(55, 12)
    out = _bathy_of(bDEMS)
    assert out[0, 0] == -50 and out[N - 1, N - 1] == 38


def test_extract_leaves_an_unknown_raster_format(gs, monkeypatch):
    (elev, bathy) = _rasters()
    gs.write_bytes(_dsf_bytes(elev, bathy, b"\0" * 20))
    _survey_is(monkeypatch, numpy.full((N, N), -6.0))
    floor = SEAF.Floor(55, 12)
    (bDEMN, bDEMS) = DSF.extract_elevation_and_bathymetry_data(55, 12, floor)
    assert _bathy_of(bDEMS)[0, 0] == -50
    assert floor.depth is None and floor.fetch(12.5, 55.5) == 1.0


def test_extract_with_a_failed_survey_marks_the_floor(gs, monkeypatch):
    # build_dsf then stops before the pools: no DSF, no texture asked
    (elev, bathy) = _rasters()
    gs.write_bytes(_dsf_bytes(elev, bathy, _info(N, N)))

    def no(*a):
        raise SEAF.SeaFloorError("no ETOPO depth for tile +55+012")
    monkeypatch.setattr(SEAF, "survey", no)
    floor = SEAF.Floor(55, 12)
    DSF.extract_elevation_and_bathymetry_data(55, 12, floor)
    assert floor.failed


def _write_tif(path, arr, nodata=None):
    from osgeo import gdal
    ds = gdal.GetDriverByName("GTiff").Create(
        str(path), arr.shape[1], arr.shape[0], 1, gdal.GDT_Float32)
    ds.SetGeoTransform((12, 0.5, 0, 56, 0, -0.5))
    if nodata is not None:
        ds.GetRasterBand(1).SetNoDataValue(nodata)
    ds.GetRasterBand(1).WriteArray(arr)
    ds = None


def test_emodnet_zeros_are_no_data(tmp_path):
    # #238: EMODnet's WCS answers 0.0 where it has no data (Nuuk, Disko
    # Bay, the Gulf of Maine were all zeros)
    pytest.importorskip("osgeo")
    p = tmp_path / "e.tif"
    _write_tif(p, numpy.array([[0.0, -12.5], [3.0, -9999.0]], numpy.float32),
               nodata=-9999.0)
    (arr, gt) = SEAF._read_emodnet(str(p))
    assert numpy.isnan(arr[0, 0]) and numpy.isnan(arr[1, 1])
    assert arr[0, 1] == -12.5 and arr[1, 0] == 3.0
    assert gt[0] == 12


def test_zero_filled_emodnet_takes_etopo(monkeypatch, tmp_path):
    pytest.importorskip("osgeo")
    p = tmp_path / "e.tif"
    _write_tif(p, numpy.zeros((2, 4), numpy.float32))
    monkeypatch.setattr(SEAF, "_emodnet",
                        lambda lat, lon: SEAF._read_emodnet(str(p)))
    et = numpy.full((4, 4), -30.0, numpy.float32)
    monkeypatch.setattr(DEPTH, "_grid",
                        lambda lat, lon, consequence="": (et, (11.5, 54.5,
                                                               13.5, 56.5)))
    out = SEAF.survey(55, 12, numpy.array([55.75, 55.25]),
                      numpy.array([12.25, 12.75]))
    assert out.tolist() == [[-30.0, -30.0], [-30.0, -30.0]]
