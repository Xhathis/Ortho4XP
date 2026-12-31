"""Beyond PHOTO_LAT a shallow sea keeps its photo only where that is water
the cloudless reference shows too, not brown or black pieces (#299)."""
import numpy
import pytest
from PIL import Image

import O4_Sea_Depth as DEPTH
import O4_XP_Water as XPW

XP = (12, 60, 72)
(X, Y, ZL) = (5456, 18640, 16)  # Cook Inlet, 61 N


@pytest.fixture
def sea(monkeypatch):
    monkeypatch.setattr(DEPTH, "sea_depth_fade", True)
    monkeypatch.setattr(XPW, "water_map",
                        lambda lat, lon, srcs=None: numpy.ones((1, 1, 3)))
    monkeypatch.setattr(XPW, "map_colours",
                        lambda wmap, la, lo, lat, lon: numpy.full(
                            (len(lat), len(lon), 3), XP, numpy.float32))
    monkeypatch.setattr(DEPTH, "depth_weights", lambda la, lo, lat, lon:
                        numpy.zeros((len(lat), len(lon)), numpy.float32))


def _blend(photo, ref):
    ref3 = None if ref is None else Image.new("RGB", (768, 768), ref)
    out = numpy.asarray(XPW.blend_water_colour(
        Image.new("RGB", (256, 256), photo), Image.new("L", (64, 64), 0),
        61, -150, X, Y, ZL, ref3=ref3), float)
    return out.mean(axis=(0, 1))


def _is(a, colour):
    return numpy.abs(a - numpy.array(colour)).max() < 4


@pytest.mark.parametrize("photo", [(75, 45, 20), (10, 8, 2), (70, 70, 50)])
@pytest.mark.parametrize("ref", [(70, 70, 55), None])
def test_brown_and_black_are_no_clear_shallows(sea, photo, ref):
    assert _is(_blend(photo, ref), XP)


def test_a_photo_unlike_the_reference_gives_way(sea):
    assert _is(_blend((150, 190, 90), (20, 60, 80)), XP)


@pytest.mark.parametrize("water", [(40, 130, 120), (165, 160, 110)])
def test_shallows_and_tidal_flats_keep_their_photo(sea, water):
    assert _is(_blend(water, water), water)
    assert _is(_blend(water, None), water)


def test_not_mud_leaves_light_and_green_water(sea):
    w = [float(DEPTH.not_mud(numpy.full((8, 8, 3), c, numpy.float32),
                             25.0).mean())
         for c in ((165, 160, 110), (30, 90, 80), (75, 45, 20), (5, 20, 12))]
    assert w[0] == w[1] == 1 and w[2] == w[3] == 0
