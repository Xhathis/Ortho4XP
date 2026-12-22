"""Sharpest imagery (#189): a texture soft on land is replaced by a
candidate provider's when that one is clearly sharper there."""
import numpy
from PIL import Image, ImageFilter
import pytest

import O4_Colour_Field as CF
import O4_Imagery_Utils as IMG

RNG = numpy.random.default_rng(189)
SIZE = 512  # a small texture: 16 x 16 pieces of 32 px


def noise(size, spread=30, base=90, colour=(1.0, 1.0, 1.0)):
    # dark enough that almost no pixel reads as snow (snow_share)
    a = base + RNG.normal(0, spread, (size, size, 1)) * numpy.array(colour)
    return Image.fromarray(numpy.clip(a, 0, 255).astype(numpy.uint8), "RGB")


def soft(size):
    return noise(size).filter(ImageFilter.GaussianBlur(4))


@pytest.fixture
def cands(monkeypatch):
    """Candidate S serves sharp noise, candidate W white snow; asked
    records (code, x, y)."""
    asked = []
    images = {"S": lambda n: noise(n), "W": lambda n: Image.new("RGB", (n, n), (250, 250, 250))}

    def piece(zl, x, y, provider, session, report=None, fallback=True,
              max_down_sample=None):
        asked.append((provider["code"], x, y))
        return (1, images[provider["code"]](SIZE // 16))

    def texture(tilbox, zl, provider, progress=None, report=None):
        return (1, images[provider["code"]](SIZE))
    monkeypatch.setattr(IMG, "get_wmts_image", piece)
    monkeypatch.setattr(IMG, "build_texture_from_tilbox", texture)
    monkeypatch.setattr(IMG, "providers_dict", {
        c: {"code": c, "grid_type": "webmercator"} for c in ("T", "S", "W")})
    monkeypatch.setattr(IMG, "sharpest_candidates", ["W", "S"])
    return asked


BOX = (1600, 800, 1616, 816)
LAND = numpy.ones((16, 16), bool)


def test_piece_details():
    d_sharp = IMG.piece_details(noise(SIZE))
    d_soft = IMG.piece_details(soft(SIZE))
    assert d_sharp.shape == (16, 16)
    assert d_sharp.min() > 3 * d_soft.max()


def test_soft_texture_takes_the_sharper_candidate(cands):
    r = IMG._sharper_texture(BOX, 15, IMG.providers_dict["T"], soft(SIZE), LAND)
    assert r is not None and r[0] == "S"
    assert len([a for a in cands if a[0] == "S"]) == IMG.SHARP_SAMPLE


def test_sharp_texture_is_not_judged(cands):
    assert IMG._sharper_texture(BOX, 15, IMG.providers_dict["T"], noise(SIZE), LAND) is None
    assert not cands


def test_snowier_candidate_refused(cands, monkeypatch):
    monkeypatch.setattr(IMG, "sharpest_candidates", ["W"])
    assert IMG._sharper_texture(BOX, 15, IMG.providers_dict["T"], soft(SIZE), LAND) is None


def test_water_only_texture_not_judged(cands):
    water = numpy.zeros((16, 16), bool)
    assert IMG._sharper_texture(BOX, 15, IMG.providers_dict["T"], soft(SIZE), water) is None
    assert IMG._sharper_texture(BOX, 15, IMG.providers_dict["T"], soft(SIZE), None) is None
    assert not cands


def test_only_land_pieces_are_sampled(cands):
    land = numpy.zeros((16, 16), bool)
    land[:, :4] = True
    IMG._sharper_texture(BOX, 15, IMG.providers_dict["T"], soft(SIZE), land)
    assert cands and all(x - BOX[0] < 4 for (c, x, y) in cands)


def test_not_sharp_enough(cands, monkeypatch):
    # a candidate only a little sharper than the own image
    own = soft(SIZE)
    monkeypatch.setattr(IMG, "get_wmts_image", lambda zl, x, y, p, s, **k: (
        1, own.crop((0, 0, 32, 32))))
    assert IMG._sharper_texture(BOX, 15, IMG.providers_dict["T"], own, LAND) is None


def test_land_pieces_from_the_mesh(monkeypatch):
    monkeypatch.setattr(CF, "all_water", {})
    assert IMG.land_pieces("+10+010", 0, 0, 4) is None
    # a water triangle over the west half of the texture of tiles (0, 0) to
    # (16, 16) at ZL 4 (the whole world): lon -180..0
    tris = numpy.array([[[-180, 85], [-0.1, 85], [-0.1, -85]],
                        [[-180, 85], [-0.1, -85], [-180, -85]]], numpy.float32)
    monkeypatch.setattr(CF, "all_water", {"+10+010": tris})
    land = IMG.land_pieces("+10+010", 0, 0, 4)
    assert not land[:, :7].any() and land[:, 9:].all()


def test_set_inland_water_keeps_all_water(monkeypatch):
    monkeypatch.setattr(CF, "inland_water", {})
    monkeypatch.setattr(CF, "all_water", {})
    nc = numpy.zeros(5 * 4)
    nc[0::5] = [0, 1, 0, 1]
    nc[1::5] = [0, 0, 1, 1]
    CF.set_inland_water("k", nc, [0, 1, 2, 1, 3, 2], [1, 2])
    assert CF.inland_water["k"].shape == (1, 3, 2)
    assert CF.all_water["k"].shape == (2, 3, 2)


def test_setting_listed():
    import O4_Cfg_Vars as CFGV
    assert CFGV.cfg_vars["sharpest_imagery"]["default"] is False
    assert CFGV.cfg_vars["sharpest_candidates"]["default"] == ["Arc@", "WB2015", "BI"]


def _half_snow(size):
    """Soft land in the west half, white snow in the east half."""
    im = soft(size)
    im.paste((250, 250, 250), (size // 2, 0, size, size))
    return im


def test_snowfield_is_not_soft(cands):
    """A glacier is flat because snow is (Vatnajokull, +64-018: 47 of 56
    textures the probe would swap were 70%+ snow, swapped for darker
    captures of the ice: a patchwork). White pieces are left to
    snow_free_imagery (#199, 2026-12-14)."""
    white = Image.new("RGB", (SIZE, SIZE), (248, 248, 250))
    assert IMG._sharper_texture(BOX, 15, IMG.providers_dict["T"], white, LAND) is None
    assert not cands


def test_white_pieces_are_not_sampled(cands):
    r = IMG._sharper_texture(BOX, 15, IMG.providers_dict["T"], _half_snow(SIZE), LAND)
    assert r is not None and r[0] == "S"
    assert cands and all(x - BOX[0] < 8 for (c, x, y) in cands)


def test_sharp_land_with_a_snowfield_is_not_judged(cands):
    """Sharp land and a snowfield: the median over both read soft."""
    im = noise(SIZE)
    im.paste((250, 250, 250), (0, 0, SIZE, SIZE * 5 // 8))
    assert IMG._sharper_texture(BOX, 15, IMG.providers_dict["T"], im, LAND) is None
    assert not cands


@pytest.mark.parametrize("no_data,noted", [(False, True), (True, False)])
def test_failed_candidate_download_is_noted(cands, monkeypatch, no_data,
                                            noted):
    """#241: a candidate whose pieces could not be downloaded is left out,
    and the texture's choice says so; a 404 (no imagery there) is not a
    failure."""
    def piece(zl, x, y, provider, session, report=None, fallback=True,
              max_down_sample=None):
        if report is not None:
            report.missed(no_data)
        return (0, Image.new("RGB", (SIZE // 16,) * 2, "white"))
    monkeypatch.setattr(IMG, "get_wmts_image", piece)
    fails = set()
    assert IMG._sharper_texture(BOX, 15, IMG.providers_dict["T"],
                                soft(SIZE), LAND, fails) is None
    assert (fails == {"sharpest"}) is noted
