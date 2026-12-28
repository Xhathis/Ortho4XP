"""Pale roofs, sand and grey fields are not snow (#290): the snow choices
(#178, #179) need white in whole areas, or white in the block at all."""
import numpy
from PIL import Image
import pytest

import O4_Imagery_Utils as IMG
from test_imagery_fallback import provider
from test_snow_free_imagery import GROUND, SNOW, textured

ROOF = (215, 215, 220)


def town(size=1024, step=16, roof=8):
    """Green ground with a pale roof in every step x step square."""
    im = textured(GROUND, size)
    tile = Image.new("RGB", (roof, roof), ROOF)
    for y in range(0, size, step):
        for x in range(0, size, step):
            im.paste(tile, (x, y))
    return im


def snowfield(pieces, size=1024):
    """Green ground whose first pieces (of 16 x 16) are snow."""
    im = textured(GROUND, size)
    px = size // 16
    for k in range(pieces):
        im.paste(textured(SNOW, px, seed=k + 1), (k % 16 * px, k // 16 * px))
    return im


def test_specks_are_not_solid():
    # as much white as a snowy texture, but nowhere a whole piece of it
    assert IMG.snow_share(town()) > 2 * IMG.SNOW_MIN
    assert not IMG.solid_white(town())
    assert IMG.solid_white(snowfield(24))
    assert not IMG.solid_white(snowfield(IMG.SOLID_PIECES - 1))


@pytest.fixture
def summer(monkeypatch):
    """Provider A has bare ground everywhere."""
    asked = []

    def build(tilbox, zl, prov, progress=None, report=None):
        asked.append(prov["code"])
        side = (tilbox[2] - tilbox[0]) * 64
        return 1, textured(GROUND, side, seed=9, noise=30)

    provs = {c: dict(provider(c), max_zl=19) for c in ("T", "A")}
    monkeypatch.setattr(IMG, "providers_dict", provs)
    monkeypatch.setattr(IMG, "imagery_fallback", ["A"])
    monkeypatch.setattr(IMG, "build_texture_from_tilbox", build)
    return provs["T"], asked


def test_town_keeps_its_own_photo(summer):
    (own, asked) = summer
    box = (0, 0, 16, 16)
    assert IMG._snow_free_texture(box, 18, own, town()) is None
    assert asked == []          # and nothing is downloaded for it
    got = IMG._snow_free_texture(box, 18, own, snowfield(24))
    assert got and got[0] == "A"


def pieces_run(monkeypatch, block_piece):
    """_snow_free_pieces on green ground with block_piece at row 5, col 5."""
    size = 64
    im = textured(GROUND, 16 * size)
    im.paste(block_piece, (5 * size, 5 * size))
    own = dict(provider("T"), tile_size=size, max_zl=19)
    alt = dict(provider("A"), tile_size=size, max_zl=19)
    monkeypatch.setattr(IMG, "_alt_providers", lambda *a, **k: [alt])
    monkeypatch.setattr(
        IMG, "_choice_piece",
        lambda *a, **k: (1, textured(GROUND, size, seed=4, noise=30)))
    before = numpy.asarray(im).copy()
    used = IMG._snow_free_pieces(im, (0, 0, 16, 16), 18, own)
    return used, numpy.array_equal(before, numpy.asarray(im))


def test_grey_field_is_not_snow_in_shade(monkeypatch):
    field = textured((140, 142, 150), 64, seed=2, noise=4)
    white = float(IMG.piece_snow(field, pieces=1, kind="white")[0, 0])
    assert white < 0.01
    assert float(IMG.piece_snow(field, pieces=1)[0, 0]) > IMG.PIECE_SNOW_MIN
    (used, same) = pieces_run(monkeypatch, field)
    assert used == {} and same


def test_white_block_still_goes(monkeypatch):
    (used, same) = pieces_run(monkeypatch, textured(SNOW, 64, seed=2))
    assert used == {"A": 1} and not same
