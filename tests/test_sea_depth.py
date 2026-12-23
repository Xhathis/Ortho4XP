"""Sea depth for the colour under XP12 water (#187): the photo's colour
stays where the sea is shallow, fades to X-Plane's where it is deep."""
import os
import types

import numpy
from osgeo import gdal, osr
import pytest

import O4_File_Names as FNAMES
import O4_Sea_Depth as DEPTH
import O4_XP_Water as XPW

gdal.UseExceptions()


@pytest.fixture
def clean(monkeypatch, tmp_path):
    monkeypatch.setattr(FNAMES, "Elevation_dir", str(tmp_path / "Elevation_data"))
    monkeypatch.setattr(DEPTH, "_grids", {})
    monkeypatch.setattr(DEPTH, "_failed", set())
    monkeypatch.setattr(DEPTH, "_told", set())
    monkeypatch.setattr(DEPTH, "sea_depth_fade", True)
    return tmp_path


def _grid(lat, lon, west, east):
    """A tile grid: depth `west` m in the west half, `east` in the east."""
    n = 120
    a = numpy.full((n, n), -east, numpy.float32)
    a[:, : n // 2] = -west
    return (a, DEPTH._bounds(lat, lon))


def test_etopo_name():
    assert DEPTH.etopo_name(25.5, -77.2) == "N30W090"
    assert DEPTH.etopo_name(61.3, -45.8) == "N75W060"
    assert DEPTH.etopo_name(-0.5, 10) == "N00E000"
    assert DEPTH.etopo_name(-20, -170) == "S15W180"


def test_shallow_keeps_photo_deep_fades(clean):
    DEPTH._grids[(25, -78)] = _grid(25, -78, 3.0, 200.0)
    lat = numpy.array([25.5])
    lon = numpy.array([-77.9, -77.1])
    w = DEPTH.depth_weights(25, -78, lat, lon)
    assert w.shape == (1, 2)
    assert w[0, 0] == 0 and w[0, 1] == 1


def test_land_in_etopo_counts_as_shallow(clean):
    DEPTH._grids[(25, -78)] = _grid(25, -78, -5.0, -5.0)  # +5 m: land
    w = DEPTH.depth_weights(25, -78, numpy.array([25.5]), numpy.array([-77.5]))
    assert w[0, 0] == 0


def test_ramp_between_the_depths(clean):
    DEPTH._grids[(25, -78)] = _grid(25, -78, 20.0, 20.0)
    w = DEPTH.depth_weights(25, -78, numpy.array([25.5]), numpy.array([-77.5]))
    assert w[0, 0] == pytest.approx(0.5)


def test_off_gives_none(clean, monkeypatch):
    monkeypatch.setattr(DEPTH, "sea_depth_fade", False)
    DEPTH._grids[(25, -78)] = _grid(25, -78, 3.0, 3.0)
    assert DEPTH.depth_weights(25, -78, numpy.array([25.5]), numpy.array([-77.5])) is None


def test_failure_is_remembered_and_fails_the_conversion(clean, monkeypatch):
    # #246: no fade by the shore distance alone beside neighbours faded by
    # ETOPO; the texture's conversion fails, the tile is built again
    calls = []

    def boom(lat, lon):
        calls.append(1)
        raise RuntimeError("HTTP 503")
    monkeypatch.setattr(DEPTH, "make_tile", boom)
    for _ in range(3):
        with pytest.raises(OSError, match="ETOPO"):
            DEPTH.depth_weights(25, -78, numpy.array([25.5]),
                                numpy.array([-77.5]))
    assert len(calls) == 1


def test_etopo_download_is_retried(clean, monkeypatch):
    monkeypatch.setattr(DEPTH, "ETOPO_WAIT", 0)
    cleared = []
    monkeypatch.setattr(DEPTH.gdal, "VSICurlClearCache",
                        lambda: cleared.append(1))
    tries = []

    def once(lat, lon):
        tries.append(1)
        if len(tries) < 3:
            raise RuntimeError("HTTP response code: 503")
        return True
    monkeypatch.setattr(DEPTH, "_make_tile_once", once)
    assert DEPTH.make_tile(25, -78)
    assert len(tries) == 3 and len(cleared) == 2


def test_etopo_download_gives_up_after_its_tries(clean, monkeypatch):
    monkeypatch.setattr(DEPTH, "ETOPO_WAIT", 0)
    monkeypatch.setattr(DEPTH.gdal, "VSICurlClearCache", lambda: None)
    tries = []

    def once(lat, lon):
        tries.append(1)
        raise OSError("connection reset")
    monkeypatch.setattr(DEPTH, "_make_tile_once", once)
    with pytest.raises(OSError, match="reset"):
        DEPTH.make_tile(25, -78)
    assert len(tries) == DEPTH.ETOPO_TRIES


def test_each_consequence_of_a_failure_is_logged_once(clean, monkeypatch):
    # sea_depth_fade asks first; sea_bathymetry's consequence differs and
    # must be in the log too (2026-12-17 review)
    logged = []
    monkeypatch.setattr(DEPTH.UI, "lvprint", lambda level, *a: logged.append(
        " ".join(str(x) for x in a)))

    def boom(lat, lon):
        raise RuntimeError("HTTP 503")
    monkeypatch.setattr(DEPTH, "make_tile", boom)
    for _ in range(2):
        assert DEPTH._grid(25, -78) is None
        assert DEPTH._grid(25, -78, "its floor stays.") is None
    assert len(logged) == 2
    assert "not converted" in logged[0] and "its floor stays." in logged[1]


def test_make_tile_from_a_local_file(clean, monkeypatch):
    src = clean / "etopo.tif"
    ds = gdal.GetDriverByName("GTiff").Create(str(src), 3600, 3600, 1, gdal.GDT_Float32)
    ds.SetGeoTransform((-90, 1 / 240, 0, 30, 0, -1 / 240))
    srs = osr.SpatialReference()
    srs.ImportFromEPSG(4326)
    ds.SetProjection(srs.ExportToWkt())
    ds.GetRasterBand(1).WriteArray(numpy.full((3600, 3600), -4.0, numpy.float32))
    ds = None
    monkeypatch.setattr(DEPTH, "_sources", lambda b: [str(src)])
    w = DEPTH.depth_weights(25, -78, numpy.array([25.5]), numpy.array([-77.5]))
    assert os.path.isfile(DEPTH.tile_file(25, -78))
    assert w[0, 0] == 0  # 4 m deep: photo


def test_with_depth_takes_the_smaller(clean):
    DEPTH._grids[(25, -78)] = _grid(25, -78, 3.0, 200.0)
    # a texture on the tile's west half (ZL 12, 16 tiles wide = 1.4 deg: a
    # big one, so both halves are in it)
    w = numpy.ones((8, 8), numpy.float32)
    (til_x, til_y) = (1159, 1736)  # -78.1..-76.7 W, ~25.2-26.4 N at ZL12
    out = XPW.with_depth(w, 25, -78, til_x, til_y, 12, 8)
    assert out.min() == 0 and out.max() == 1
    assert XPW.with_depth(None, 25, -78, til_x, til_y, 12, 8) is not None


def test_offshore_shallow_texture_gets_a_mask(clean, monkeypatch):
    """No shore near (no step 2.5 masks around), but a shallow bank: the
    texture needs a mask so its sea keeps the photo's colour."""
    DEPTH._grids[(25, -78)] = _grid(25, -78, 3.0, 200.0)
    tile = types.SimpleNamespace(water_tech="XP12", imprint_masks_to_dds=True,
                                 lat=25, lon=-78, mask_zl=12)
    monkeypatch.setattr(XPW, "water_map", lambda lat, lon, srcs=None: numpy.zeros((1, 1, 3)))
    monkeypatch.setattr(XPW, "shore_fade", lambda *a, **k: None)
    assert XPW.fade_only_mask(tile, 1159, 1736, 12) is not None
    monkeypatch.setattr(DEPTH, "sea_depth_fade", False)
    assert XPW.fade_only_mask(tile, 1159, 1736, 12) is None


XP_DEEP = (20.0, 60.0, 80.0)  # X-Plane's deep water: dark blue-teal
COLOURS = {"turquoise bank": (90, 200, 190), "seagrass": (25, 60, 40),  # darker than XP_DEEP
           "grey placeholder": (200, 200, 205), "cloud": (245, 245, 245),
           "violet haze": (110, 110, 170), "deep photo": (15, 50, 90)}


def _weights(colour, n=32):
    rgb = numpy.full((n, n, 3), colour, numpy.float32)
    xp = numpy.full((n, n, 3), XP_DEEP, numpy.float32)
    return DEPTH.photo_weights(rgb, xp, 10.0)


@pytest.mark.parametrize("name", list(COLOURS))
def test_photo_shallows(name):
    """#187 v2: a turquoise bank is lighter than the deep water and of a
    clear water's colour; placeholders, clouds, haze are not clear water;
    deep water in the photo is not lighter."""
    (lighter, clear) = _weights(COLOURS[name])
    s = DEPTH.shallow_weights(None, lighter, clear)
    kept = float(s.mean()) < 0.5
    assert kept == (name == "turquoise bank"), name


def test_etopo_shallows_need_clear_water_too():
    (lighter, clear) = _weights(COLOURS["grey placeholder"])
    d = numpy.zeros_like(lighter)  # ETOPO: 0 m, keep
    assert DEPTH.shallow_weights(d, lighter, clear).min() == 1.0
    (lighter, clear) = _weights(COLOURS["seagrass"])  # darker, but clear
    assert DEPTH.shallow_weights(d, lighter, clear).max() < 0.1
    assert DEPTH.shallow_weights(None, lighter, clear).min() == 1.0


def test_blend_keeps_the_bank_photo_etopo_says_deep(clean, monkeypatch):
    """ETOPO says 200 m (its interpolated slope over the Bahamas' banks):
    the turquoise photo still stays; a grey one fades."""
    from PIL import Image
    DEPTH._grids[(25, -78)] = _grid(25, -78, 200.0, 200.0)
    monkeypatch.setattr(XPW, "water_map", lambda lat, lon, srcs=None: numpy.ones((1, 1, 3)))
    monkeypatch.setattr(XPW, "map_colours", lambda wmap, la, lo, lat, lon: numpy.full(
        (len(lat), len(lon), 3), XP_DEEP, numpy.float32))
    mask = Image.new("L", (64, 64), 0)  # all water, no shore
    for (name, keep) in (("turquoise bank", True), ("grey placeholder", False)):
        img = Image.new("RGB", (256, 256), COLOURS[name])
        out = numpy.asarray(XPW.blend_water_colour(img, mask, 25, -78, 18544, 27776, 16), float)
        near_photo = numpy.abs(out - COLOURS[name]).mean() < 10
        assert near_photo == keep, name


def test_preview_decides_offshore_mask(clean, monkeypatch):
    """ETOPO says 200 m, no shore near: the provider's preview decides."""
    from PIL import Image
    import O4_Imagery_Utils as IMG
    DEPTH._grids[(25, -78)] = _grid(25, -78, 200.0, 200.0)
    tile = types.SimpleNamespace(water_tech="XP12", imprint_masks_to_dds=True,
                                 lat=25, lon=-78, mask_zl=12)
    monkeypatch.setattr(XPW, "water_map", lambda lat, lon, srcs=None: numpy.ones((1, 1, 3)))
    monkeypatch.setattr(XPW, "map_colours", lambda wmap, la, lo, lat, lon: numpy.full(
        (len(lat), len(lon), 3), XP_DEEP, numpy.float32))
    monkeypatch.setattr(XPW, "shore_fade", lambda *a, **k: None)
    monkeypatch.setattr(IMG, "providers_dict", {"T": {"code": "T", "grid_type": "webmercator"}})
    asked = []
    for (name, want) in (("turquoise bank", True), ("deep photo", False)):
        monkeypatch.setattr(IMG, "get_wmts_image", lambda zl, x, y, p, s, **k: (
            asked.append((zl, x, y)) or (1, Image.new("RGB", (256, 256), COLOURS[name]))))
        got = XPW.fade_only_mask(tile, 18544, 27776, 16, "T") is not None
        assert got == want, name
    assert asked[0] == (12, 1159, 1736)
    # open ocean by ETOPO: no preview asked
    DEPTH._grids[(25, -78)] = _grid(25, -78, 3000.0, 3000.0)
    asked.clear()
    assert XPW.fade_only_mask(tile, 18544, 27776, 16, "T") is None and not asked


def test_photo_not_trusted_in_cold_water(clean, monkeypatch):
    """Glacial silt makes northern fjords turquoise (Ranfjord, +66+013): the
    photo test took them for a bank and kept GO2's capture seams over deep
    water. North of PHOTO_LAT only ETOPO keeps the photo (overnight review,
    2026-12-13)."""
    from PIL import Image
    DEPTH._grids[(66, 13)] = _grid(66, 13, 200.0, 200.0)
    monkeypatch.setattr(XPW, "water_map", lambda lat, lon, srcs=None: numpy.ones((1, 1, 3)))
    monkeypatch.setattr(XPW, "map_colours", lambda wmap, la, lo, lat, lon: numpy.full(
        (len(lat), len(lon), 3), XP_DEEP, numpy.float32))
    mask = Image.new("L", (64, 64), 0)
    img = Image.new("RGB", (256, 256), COLOURS["turquoise bank"])
    out = numpy.asarray(XPW.blend_water_colour(img, mask, 66, 13, 35216, 16384, 16), float)
    assert numpy.abs(out - COLOURS["turquoise bank"]).mean() > 30  # faded
    # ETOPO's shallows still keep it there
    DEPTH._grids[(66, 13)] = _grid(66, 13, 3.0, 3.0)
    out = numpy.asarray(XPW.blend_water_colour(img, mask, 66, 13, 35216, 16384, 16), float)
    assert numpy.abs(out - COLOURS["turquoise bank"]).mean() < 10


def test_no_preview_in_cold_water(clean, monkeypatch):
    import O4_Imagery_Utils as IMG
    DEPTH._grids[(66, 13)] = _grid(66, 13, 200.0, 200.0)
    tile = types.SimpleNamespace(water_tech="XP12", imprint_masks_to_dds=True,
                                 lat=66, lon=13, mask_zl=16)
    monkeypatch.setattr(XPW, "water_map", lambda lat, lon, srcs=None: numpy.ones((1, 1, 3)))
    monkeypatch.setattr(XPW, "shore_fade", lambda *a, **k: None)
    monkeypatch.setattr(IMG, "providers_dict", {"T": {"code": "T", "grid_type": "webmercator"}})
    asked = []
    monkeypatch.setattr(IMG, "get_wmts_image", lambda *a, **k: asked.append(a) or (0, None))
    assert XPW.fade_only_mask(tile, 35216, 16384, 16, "T") is None
    assert not asked


@pytest.mark.parametrize("lat,trusted", [(25, True), (35, True), (-39, True),
                                         (40, False), (-41, False), (66, False)])
def test_photo_trusted_latitudes(lat, trusted):
    assert DEPTH.photo_trusted(lat) == trusted


def test_corrupt_etopo_file_is_made_again(clean, monkeypatch):
    """A cut or corrupt extract used to stay: every later build of the tile
    warned and faded by the shore only (overnight review, 2026-12-13)."""
    path = DEPTH.tile_file(25, -78)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(b"not a tiff")
    assert DEPTH._grid(25, -78) is None
    assert not os.path.isfile(path)


def test_unclear_strip_in_a_reef_takes_the_reef_colour():
    """A white capture strip in Anegada's turquoise reef (2026-12-18) went
    to X-Plane's deep navy: it takes the clear photo's colour around."""
    n = 64
    rgb = numpy.full((n, n, 3), COLOURS["turquoise bank"], numpy.float32)
    rgb[:, 28:36] = (235, 235, 235)
    xp = numpy.full((n, n, 3), XP_DEEP, numpy.float32)
    (lighter, clear) = DEPTH.photo_weights(rgb, xp, 10.0)
    assert clear[32, 32] < 0.1 and lighter[32, 32] > 0.9
    out = DEPTH.shallow_colours(rgb, xp, None, lighter, clear, 10.0)
    assert numpy.allclose(out[32, 32], COLOURS["turquoise bank"], atol=3)
    # open sea: no clear photo around, X-Plane's colour as before
    rgb[:] = COLOURS["grey placeholder"]
    (lighter, clear) = DEPTH.photo_weights(rgb, xp, 10.0)
    out = DEPTH.shallow_colours(rgb, xp, None, lighter, clear, 10.0)
    assert numpy.allclose(out, XP_DEEP, atol=0.5)
    # deep water (no bottom seen, ETOPO deep) keeps X-Plane's colour
    deep = numpy.full((n, n, 3), COLOURS["deep photo"], numpy.float32)
    (lighter, clear) = DEPTH.photo_weights(deep, xp, 10.0)
    out = DEPTH.shallow_colours(deep, xp, numpy.ones((n, n)), lighter,
                                clear, 10.0)
    assert numpy.allclose(out, XP_DEEP, atol=0.5)


@pytest.mark.parametrize("failed", [True, False])
def test_failed_preview_fails_the_dsf_build(clean, monkeypatch, failed):
    """#250: a failed preview request made the texture's sea plain water;
    the DSF build fails instead. A 404 (no image there) stays "not
    shallow"."""
    import O4_Imagery_Utils as IMG
    DEPTH._grids[(25, -78)] = _grid(25, -78, 200.0, 200.0)
    tile = types.SimpleNamespace(water_tech="XP12", imprint_masks_to_dds=True,
                                 lat=25, lon=-78, mask_zl=12)
    monkeypatch.setattr(XPW, "water_map", lambda lat, lon, srcs=None: numpy.ones((1, 1, 3)))
    monkeypatch.setattr(XPW, "shore_fade", lambda *a, **k: None)
    monkeypatch.setattr(IMG, "providers_dict", {"T": {"code": "T", "grid_type": "webmercator"}})

    def answer(zl, x, y, p, s, report=None, **k):
        if failed:
            report.failed += 1
        else:
            report.no_data += 1
        return (0, None)
    monkeypatch.setattr(IMG, "get_wmts_image", answer)
    if failed:
        with pytest.raises(OSError, match="preview"):
            XPW.fade_only_mask(tile, 18544, 27776, 16, "T")
    else:
        assert XPW.fade_only_mask(tile, 18544, 27776, 16, "T") is None


def test_photo_trust_by_the_texture_not_the_tile():
    # #269: a -41 tile's texture at 40.2 S is trusted as in the -40 tile
    assert not DEPTH.photo_trusted(-41)
    assert DEPTH.photo_trusted_at(-40.2 + 0.4) and not DEPTH.photo_trusted_at(-40.2)
    assert DEPTH.photo_trusted_at(-39.99) and DEPTH.photo_trusted_at(39.9)


def test_failed_preview_is_an_imagery_error(clean, monkeypatch):
    """A preview request that failed raises PreviewError, which step 3
    counts as imagery that did not come (retried later in a batch), not
    a broken DSF (review 2026-12-23 part 1, R3)."""
    import O4_Imagery_Utils as IMG
    DEPTH._grids[(25, -78)] = _grid(25, -78, 200.0, 200.0)
    tile = types.SimpleNamespace(water_tech="XP12", imprint_masks_to_dds=True,
                                 lat=25, lon=-78, mask_zl=12)
    monkeypatch.setattr(XPW, "water_map", lambda lat, lon, srcs=None: numpy.ones((1, 1, 3)))
    monkeypatch.setattr(XPW, "shore_fade", lambda *a, **k: None)
    monkeypatch.setattr(IMG, "providers_dict", {"T": {"code": "T", "grid_type": "webmercator"}})

    def failed(zl, x, y, p, s, report=None, **k):
        report.failed = True
        return (0, None)
    monkeypatch.setattr(IMG, "get_wmts_image", failed)
    with pytest.raises(XPW.PreviewError):
        XPW.fade_only_mask(tile, 18544, 27776, 16, "T")
    assert issubclass(XPW.PreviewError, OSError)
