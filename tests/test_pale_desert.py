"""Pale desert is no snow, a winter capture on flat land is (#300), a big
lake above the sea is no shallow (#301), and northern shallows need the
reference's word (#302)."""
import types

import numpy
import pytest
from PIL import Image

import O4_Colour_Field as CF
import O4_Imagery_Utils as IMG
import O4_Sea_Depth as DEPTH
import O4_XP_Water as XPW
import test_north_shallows as NS
from test_north_shallows import XP, _blend, _is

sea = NS.sea  # its fixture

SAND = (214, 170, 110)
PALE = (222, 212, 204)
BROWN = (110, 90, 60)


def _field(photo, ref):
    out = CF.apply(Image.new("RGB", (256, 256), photo),
                   Image.new("RGB", (256, 256), ref))
    return None if out is None else numpy.asarray(out, float).mean((0, 1))


def test_pale_sand_takes_the_deserts_colour():
    out = _field(PALE, SAND)
    assert numpy.abs(out - SAND).max() < 12


def test_snow_over_brown_summer_ground_stays():
    assert _field((240, 242, 245), BROWN) is None


def test_a_cloud_over_desert_stays_white():
    im = Image.new("RGB", (256, 256), PALE)
    im.paste((252, 252, 252), (100, 100, 110, 110))
    out = numpy.asarray(CF.apply(im, Image.new("RGB", (256, 256), SAND)))
    assert out[104, 104].min() > 235


def _patchy(white, side):
    im = Image.new("RGB", (512, 512), BROWN)
    im.paste(white, (0, 0, side, side))
    return im


def test_winter_pieces():
    assert IMG.winter_pieces(_patchy((250, 252, 254), 256)).sum() == 64
    # concrete, roofs and pale sand are not that white
    assert IMG.winter_pieces(_patchy((205, 205, 200), 256)).sum() == 0
    assert IMG.winter_pieces(_patchy((250, 252, 254), 64)
                             ).sum() < IMG.WINTER_PIECES


def _lake_mesh(level):
    # two triangles over a quarter of the tile
    nc = numpy.zeros(20)
    nc[0::5] = (-69, -68.5, -68.5, -69)
    nc[1::5] = (-17, -17, -16.5, -16.5)
    nc[2::5] = level
    return (nc, [0, 1, 2, 0, 2, 3])


@pytest.mark.parametrize("level, types_, lake", [
    (3810, [2, 2], True), (0, [2, 2], False), (3810, [1, 1], False)])
def test_big_lake_is_known_by_its_level(monkeypatch, level, types_, lake):
    for name in ("inland_water", "all_water", "max_altitude", "heights",
                 "big_lakes"):
        monkeypatch.setattr(CF, name, {})
    (nc, tris) = _lake_mesh(level)
    CF.set_inland_water("-17-069", nc, tris, types_)
    n = 2 ** 16
    x = int((-68.8 + 180) / 360 * n) // 16 * 16
    y = 35840  # 16.7 S
    assert XPW.big_lake(-17, -69, x, y, 16) is lake
    assert not XPW.big_lake(-17, -69, x + 160, y, 16)
    monkeypatch.setattr(DEPTH, "sea_depth_fade", True)
    monkeypatch.setattr(XPW, "water_map", lambda la, lo: 1)
    tile = types.SimpleNamespace(lat=-17, lon=-69, water_tech="XP12",
                                 imprint_masks_to_dds=True, mask_zl=16)
    if lake:
        assert XPW.fade_only_mask(tile, x, y, 16).getextrema() == (0, 0)


def test_a_big_lake_takes_the_references_colour(sea):
    lake = (10, 40, 28)
    out = numpy.asarray(XPW.blend_water_colour(
        Image.new("RGB", (256, 256), (90, 95, 100)),
        Image.new("L", (64, 64), 0), 61, -150, 5456, 18640, 16,
        ref3=Image.new("RGB", (768, 768), lake),
        water3=numpy.ones((768, 768), numpy.float32)), float)
    assert _is(out.mean((0, 1)), lake)


def test_land_past_the_border_lends_the_lake_no_colour(monkeypatch):
    ref = Image.new("RGB", (768, 768), (10, 40, 28))
    ref.paste((170, 150, 110), (0, 0, 300, 768))
    monkeypatch.setattr(CF, "tile_box", lambda *a: (300, 768, 0, 768))
    out = XPW.lake_colours(numpy.ones((768, 768), numpy.float32), ref, -17,
                           -69, 20192, 35840, 16,
                           numpy.full((64, 64, 3), XP, numpy.float32))
    assert _is(out[32, 20], (10, 40, 28))


def test_grey_reference_keeps_no_northern_photo(sea):
    # the North Sea: photo and reference agree, neither shows a bottom
    assert _is(_blend((20, 45, 40), (20, 45, 40)), XP)
