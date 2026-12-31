"""On flat land white is snow only where no ground shows (#292): pale
fields, aprons and gravel lie in whole areas as snow does."""
import math

import numpy
import pytest
from PIL import Image

import O4_Colour_Field as CF
import O4_Imagery_Utils as IMG
import test_snow_free_imagery as SFI
from test_false_snow import snowfield
from test_imagery_fallback import provider
from test_snow_free_imagery import GROUND, SNOW, textured

alts = SFI.alts  # its fixture

KEY = "+48+011"
(LAT, LON) = (48, 11)


def texture_at(lat, lon, zl):
    n = 2 ** zl
    x = int((lon + 180) / 360 * n) // 16 * 16
    y = int((1 - math.asinh(math.tan(math.radians(lat))) / math.pi)
            / 2 * n) // 16 * 16
    return x, y


def mesh(slope):
    """Nodes every 0.004 deg, rising slope m per degree of longitude."""
    (lo, la) = numpy.meshgrid(numpy.linspace(LON, LON + 1, 251),
                              numpy.linspace(LAT, LAT + 1, 251))
    nc = numpy.zeros(5 * lo.size)
    nc[0::5] = lo.ravel()
    nc[1::5] = la.ravel()
    nc[2::5] = 400 + slope * (lo.ravel() - LON)
    return nc


@pytest.fixture
def ground(monkeypatch):
    for name in ("inland_water", "all_water", "max_altitude", "heights"):
        monkeypatch.setattr(CF, name, {})

    def build(slope):
        CF.set_inland_water(KEY, mesh(slope), [0, 1, 2], [0])
    return build


@pytest.mark.parametrize("zl", [16, 18])
def test_relief_is_height_over_width(ground, zl):
    (x, y) = texture_at(48.5, 11.5, zl)
    assert CF.relief(KEY, x, y, zl) is None       # no mesh known
    assert not IMG.flat_land(KEY, x, y, zl)       # then as before
    metres = 111320 * math.cos(math.radians(48.5))  # of one degree
    ground(0.1 * metres)
    assert CF.relief(KEY, x, y, zl) == pytest.approx(0.09, abs=0.02)
    assert not IMG.flat_land(KEY, x, y, zl)
    ground(0.005 * metres)
    assert IMG.flat_land(KEY, x, y, zl)


def test_relief_outside_the_tile(ground):
    ground(0)
    (x, y) = texture_at(50.5, 11.5, 16)
    assert CF.relief(KEY, x, y, 16) is None


def test_odd_tile_name_has_no_relief(ground):
    CF.set_inland_water("k", mesh(0), [0, 1, 2], [0])
    assert CF.relief("k", 0, 0, 16) is None


def test_bare_ground():
    assert IMG.bare_ground(textured(GROUND)) > 0.8
    assert IMG.bare_ground(textured(SNOW)) < IMG.FLAT_GROUND_MAX
    assert IMG.bare_ground(Image.new("RGB", (64, 64), (200, 170, 130))) == 1


@pytest.mark.parametrize("slope, own, code", [
    (0, snowfield(64), None),         # pale areas on flat green land
    (0, textured(SNOW, seed=1), "A"),   # flat land under snow
    (8000, snowfield(64), "A"),       # snow above a green valley
])
def test_download(alts, ground, tmp_path, monkeypatch,
                  slope, own, code):
    (images, asked) = alts
    images["T"] = (own, 1, 0)
    images["A"] = (textured(GROUND, seed=2, noise=30), 1, 0)
    monkeypatch.setattr(IMG, "snow_free_imagery", True)
    monkeypatch.setattr(IMG, "snow_free_imgs", {})
    monkeypatch.setattr(IMG, "snow_seen", {})
    monkeypatch.setattr(IMG, "_snow_free_pieces", lambda *a, **k: {})
    ground(slope)
    (x, y) = texture_at(48.5, 11.5, 16)
    d = tmp_path / "+40+010" / KEY / "GO2_16"
    assert IMG.download_jpeg_ortho(str(d), "x.jpg", x, y, 16, "T")
    assert IMG.snow_free_imgs.get(KEY, {}).get("x.jpg") == code
    seen = IMG.snow_seen[KEY]["x.jpg"]
    if code is None:
        # it neither makes a region nor joins one
        assert not seen["snowy"] and not seen["light"]
        assert {c for (c, _) in asked} == {"T"}
    else:
        assert seen["snowy"]


@pytest.mark.parametrize("reference, code", [
    ((60, 50, 35), "A"),        # dark ground: the white is snow
    ((190, 185, 175), None),    # bright there too: concrete, fields
    (None, None),               # no reference: as before, but noted
])
def test_drifts(alts, ground, tmp_path, monkeypatch, reference, code):
    (images, asked) = alts
    im = textured(GROUND)
    n = im.size[0]
    for k in range(0, n, n // 8):  # stripes: no piece is full of snow
        im.paste((245, 247, 250), (k, 0, k + n // 40, n))
    assert IMG.winter_pieces(im).sum() == 0
    images["T"] = (im, 1, 0)
    images["A"] = (textured(GROUND, seed=2, noise=30), 1, 0)
    monkeypatch.setattr(IMG, "snow_free_imagery", True)
    monkeypatch.setattr(IMG, "snow_free_imgs", {})
    monkeypatch.setattr(IMG, "snow_seen", {})
    monkeypatch.setattr(IMG, "_snow_free_pieces", lambda *a, **k: {})
    monkeypatch.setattr(
        IMG, "colour_reference", lambda *a: None if reference is None
        else Image.new("RGB", (256, 256), reference))
    ground(0)
    (x, y) = texture_at(48.5, 11.5, 16)
    d = tmp_path / "+40+010" / KEY / "GO2_16"
    assert IMG.download_jpeg_ortho(str(d), "x.jpg", x, y, 16, "T")
    assert IMG.snow_free_imgs.get(KEY, {}).get("x.jpg") == code


def test_no_reference_is_noted(monkeypatch):
    monkeypatch.setitem(IMG.providers_dict, IMG.COLOUR_REF, {})
    monkeypatch.setattr(IMG, "colour_reference", lambda *a: None)
    fails = set()
    assert not IMG._snow_drifts(textured(GROUND), KEY, 0, 0, 16, fails)
    assert fails == {"snow_free"}


@pytest.mark.parametrize("flat, side, piece, taken", [
    (False, 1, SNOW, True),
    (True, 1, SNOW, False),              # a roof or a field
    (True, 3, SNOW, True),               # a winter capture's rectangle
])
def test_pieces(monkeypatch, flat, side, piece, taken):
    size = 64
    im = textured(GROUND, 16 * size)
    im.paste(textured(piece, side * size, seed=2), (5 * size, 5 * size))
    own = dict(provider("T"), tile_size=size, max_zl=19)
    alt = dict(provider("A"), tile_size=size, max_zl=19)
    monkeypatch.setattr(IMG, "_alt_providers", lambda *a, **k: [alt])
    monkeypatch.setattr(
        IMG, "_choice_piece",
        lambda *a, **k: (1, textured(GROUND, size, seed=4, noise=30)))
    used = IMG._snow_free_pieces(im, (0, 0, 16, 16), 18, own, flat)
    assert used == ({"A": side * side} if taken else {})
