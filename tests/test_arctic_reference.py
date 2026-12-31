"""The colour reference in the far north and over ice: its first edition
north of ~72 N and under Greenland's white mask (#296), ice caps brought to
one snow colour (#297), no lake takes the colour of ice (#298)."""
import types

import numpy
from PIL import Image
import pytest

import O4_Colour_Field as CF
import O4_Geo_Utils as GEO
import O4_Imagery_Utils as IMG

NEW = (120, 190, 160)  # the 2023 mosaic's green far north
OLD = (130, 110, 85)


@pytest.fixture
def editions(monkeypatch):
    """Both editions of the reference, a plain colour each; asked: the
    codes downloaded."""
    colours = {"EOX": NEW, "EOX16": OLD}
    asked = []
    for code in colours:
        monkeypatch.setitem(IMG.providers_dict, code, {
            "code": code, "imagery_dir": "grouped", "max_zl": "14",
            "request_type": "tms", "grid_type": "webmercator"})

    def fake(zl, x, y, provider, session, **kw):
        asked.append(provider["code"])
        return (True, Image.new("RGB", (256, 256), colours[provider["code"]]))
    monkeypatch.setattr(IMG, "get_wmts_image", fake)
    return types.SimpleNamespace(colours=colours, asked=asked)


def _texture(lat, lon):
    (x, y) = GEO.wgs84_to_orthogrid(lat, lon, 16)
    return types.SimpleNamespace(lat=int(lat), lon=int(lon // 1)), x, y


def _ref(lat, lon):
    (tile, x, y) = _texture(lat, lon)
    return numpy.asarray(IMG.colour_reference(tile, x, y, 16)).astype(int)


def test_only_the_new_edition_south_of_the_far_north(editions):
    assert numpy.abs(_ref(66.5, 14.5) - NEW).max() <= 3
    assert editions.asked == ["EOX"]


def test_only_the_first_edition_in_the_far_north(editions):
    assert numpy.abs(_ref(79.5, -84.5) - OLD).max() <= 3
    assert editions.asked == ["EOX16"]


def test_the_editions_blend_without_a_step(editions):
    (tile, x, y) = _texture(72.2, 25.5)
    a = numpy.asarray(IMG.colour_reference(tile, x, y, 16)).astype(int)
    b = numpy.asarray(IMG.colour_reference(tile, x, y + 16, 16)).astype(int)
    assert numpy.abs(a[-1] - b[0]).max() <= 2
    assert (a[:, 0, 0] > NEW[0]).all() and (a[:, 0, 0] < OLD[0]).all()


def test_greenlands_white_mask_is_filled(editions):
    editions.colours["EOX"] = (255, 255, 255)
    assert numpy.abs(_ref(69.5, -49.5) - OLD).max() <= 3
    # white elsewhere is snow
    assert _ref(66.6, 14.5).min() >= 250


def test_missing_first_edition_is_a_missing_reference(editions, monkeypatch):
    fake = IMG.get_wmts_image
    monkeypatch.setattr(IMG, "get_wmts_image", lambda zl, x, y, p, s, **k: (
        fake(zl, x, y, p, s, **k) if p["code"] == "EOX" else (False, None)))
    monkeypatch.setattr(IMG, "REFERENCE_WAITS", ())
    (tile, x, y) = _texture(79.7, -84.5)
    assert IMG.colour_reference(tile, x, y, 16) is None


def test_no_correction_at_the_end_of_the_cover(editions, monkeypatch):
    monkeypatch.setattr(IMG, "colour_field", True)
    (tile, x, y) = _texture(82.5, -29.5)
    im = Image.new("RGB", (512, 512), (100, 90, 70))
    assert IMG._colour_field(tile, im, x, y, 16) is im
    assert not editions.asked
    (tile, x, y) = _texture(81.6, -29.5)
    out = numpy.asarray(IMG._colour_field(tile, im, x, y, 16)).astype(int)
    full = numpy.asarray(CF.apply(im, Image.new("RGB", (768, 768), OLD), {})
                         ).astype(int)
    d = numpy.abs(out - (100, 90, 70)).sum(axis=2)
    assert 0 < d.mean() < numpy.abs(full - (100, 90, 70)).sum(axis=2).mean()


# --- ice caps -----------------------------------------------------------------

WHITE = Image.new("RGB", (768, 768), (255, 255, 255))


def _ice(rgb):
    rnd = numpy.random.default_rng(3).uniform(-6, 6, (512, 512, 1))
    return Image.fromarray((numpy.array(rgb, float) + rnd).clip(0, 255)
                           .round().astype(numpy.uint8))


def _around(im):
    return {(dx, dy): im for dx in (-1, 0, 1) for dy in (-1, 0, 1)
            if (dx, dy) != (0, 0)}


@pytest.mark.parametrize("rgb", [
    (110, 165, 115), (195, 140, 130), (135, 120, 175), (85, 80, 90),
    (253, 254, 254)])
def test_ice_of_any_tint_is_one_white(rgb):
    im = _ice(rgb)
    out = CF.apply(im, WHITE, _around(im), ice=True)
    mean = numpy.asarray(out, float).mean(axis=(0, 1))
    assert numpy.abs(mean - CF.ICE_RGB).max() < 5


def test_rock_and_melt_lakes_in_the_ice_keep_their_colour():
    a = numpy.asarray(_ice((195, 140, 130))).copy()
    a[200:230, 200:230] = (40, 38, 36)
    a[300:330, 300:330] = (0, 50, 160)
    im = Image.fromarray(a)
    out = numpy.asarray(CF.apply(im, WHITE, _around(im), ice=True)).astype(int)
    assert out[215, 215].max() < 80
    assert out[315, 315, 2] - out[315, 315, 0] > 100


def test_a_lake_in_the_references_ice_leaves_no_spot():
    im = _ice((110, 165, 115))
    ref = numpy.full((768, 768, 3), 255, numpy.uint8)
    ref[370:400, 370:400] = (0, 90, 200)
    out = numpy.asarray(CF.apply(im, Image.fromarray(ref), _around(im),
                                 ice=True), float)
    assert numpy.abs(out[228:284, 228:284].mean(axis=(0, 1))
                     - CF.ICE_RGB).max() < 8


def test_a_snow_patch_in_the_reference_is_no_ice_cap():
    im = _ice((120, 110, 90))
    ref = numpy.full((768, 768, 3), (120, 110, 90), numpy.uint8)
    ref[352:416, 352:416] = 255
    out = numpy.asarray(CF.apply(im, Image.fromarray(ref), _around(im),
                                 ice=True), float)
    assert out.mean(axis=(0, 1)).max() < 130


# --- lakes --------------------------------------------------------------------

def test_frozen_reference_gives_no_water_colour():
    ref = Image.new("RGB", (192, 192), (255, 255, 255))
    water = numpy.zeros((192, 192), numpy.float32)
    water[70:120, 70:120] = 1
    (colour, known) = CF.water_colour(ref, water, 4.0)
    assert known.max() == 0
    im = Image.new("RGB", (256, 256), (60, 90, 80))
    out = CF.lake_fade(im, colour, numpy.ones((256, 256), numpy.float32), 4.0,
                       known=known)
    assert numpy.asarray(out).max() <= 90
