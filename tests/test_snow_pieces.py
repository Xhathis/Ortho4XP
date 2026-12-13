"""Snow pieces (#179): a block of winter pieces GO2 mosaicked into a summer
texture is taken from an imagery_fallback provider that has the same pieces
at the same level with real detail and clearly less snow, its colours
following the ground around it; a snowy mountain side (snowy ring) is left
to the whole-texture choice (#178).
"""
import numpy
from PIL import Image
import pytest

import O4_Imagery_Utils as IMG
import O4_Tile_Utils as TILE
from test_imagery_fallback import provider
from test_snow_free_imagery import GROUND, SNOW, textured

N = 64  # px per piece in these tests


def grid_with(block, value=1.0, base=0.0):
    g = numpy.full((16, 16), base)
    for q in block:
        g[q] = value
    return g


def test_block_inside_ground_found():
    block = [(5, 5), (5, 6), (6, 5), (6, 6)]
    g = grid_with(block)
    g[4, 5] = 0.2   # the capture's border is not on the piece grid
    found = IMG.snow_blocks(g)
    assert len(found) == 1
    (b, ring) = found[0]
    assert b == sorted(block + [(4, 5)])
    assert (3, 4) in ring and (7, 7) in ring and (5, 5) not in ring


def test_snowy_mountain_side_left_alone():
    assert IMG.snow_blocks(numpy.ones((16, 16))) == []
    # ring with snow patches: natural snow, not a pasted capture
    g = grid_with([(5, 5)], base=0.08)
    assert IMG.snow_blocks(g) == []


def test_big_block_left_alone():
    block = [(r, c) for r in range(2, 7) for c in range(2, 7)]   # 25
    assert IMG.snow_blocks(grid_with(block)) == []
    assert len(IMG.snow_blocks(grid_with(block[:24]))) == 1


def test_corner_block_needs_ring():
    # two pieces in a corner have a ring of 4: enough; a lone corner one 3
    assert len(IMG.snow_blocks(grid_with([(0, 0)]))) == 1


def test_piece_snow():
    im = textured(GROUND, 16 * N)
    im.paste(textured(SNOW, N, seed=1), (3 * N, 2 * N))
    g = IMG.piece_snow(im)
    assert g.shape == (16, 16)
    assert g[2, 3] > 0.85
    g[2, 3] = 0
    assert g.max() < 0.01


def forest(snow_in_shade, size=N, seed=3):
    """A piece of dark green forest; with snow_in_shade, a third of its
    ground is snow in the trees' shade (light blue-grey, not white)."""
    rnd = numpy.random.default_rng(seed)
    a = numpy.empty((size, size, 3))
    a[:] = (35, 60, 35)
    a += rnd.uniform(-10, 10, (size, size, 1))
    if snow_in_shade:
        m = rnd.random((size, size)) < 0.33
        a[m] = (135, 145, 160) + rnd.uniform(-8, 8, (int(m.sum()), 1))
    return Image.fromarray(a.clip(0, 255).round().astype(numpy.uint8))


def test_snow_in_the_forest_shade_counts():
    im = Image.new("RGB", (16 * N, 16 * N))
    for r in range(16):
        for c in range(16):
            im.paste(forest((r, c) == (6, 9), seed=r * 16 + c),
                     (c * N, r * N))
    g = IMG.piece_snow(im)
    # under PIECE_SNOW_MIN as white pixels only (the old test)
    white = numpy.asarray(im.crop((9 * N, 6 * N, 10 * N, 7 * N)),
                          dtype=numpy.float32)
    assert ((white.min(axis=2) > 170)).mean() < IMG.PIECE_SNOW_MIN
    assert g[6, 9] > 0.25
    assert [b for (b, _) in IMG.snow_blocks(g)] == [[(6, 9)]]


def test_grey_rock_is_not_snow_gained():
    # grey rock in both providers: about the same shares, no swap
    own = IMG.piece_winter_share(textured((150, 152, 158), N))
    alt = IMG.piece_winter_share(textured((148, 150, 156), N, seed=2))
    assert sum(own) > IMG.PIECE_SNOW_MIN
    assert not IMG.winter_gain(own, alt)


def test_warm_rock_in_the_fallback_is_no_gain():
    # GO2's light grey rock passes the shade test; Arc shows the same rock
    # a little warm (mauve), which does not: the fallback's shade is
    # counted in any hue (+66+014, 16144_35344 and 16160_35344)
    own = IMG.piece_winter_share(textured((150, 152, 158), N))
    alt = IMG.piece_winter_share(textured((165, 155, 145), N, seed=2),
                                 any_hue=True)
    assert own[1] > 0.5
    assert not IMG.winter_gain(own, alt)
    # the summer forest has no light grey in any hue
    alt = IMG.piece_winter_share(forest(False, seed=9), any_hue=True)
    assert IMG.winter_gain(IMG.piece_winter_share(forest(True)), alt)


def test_winter_forest_gained_snow_patches_need_full_gain():
    own = IMG.piece_winter_share(forest(True))
    alt = IMG.piece_winter_share(forest(False, seed=9))
    assert IMG.winter_gain(own, alt)
    # late summer snow patches: white, a little less in the fallback
    assert not IMG.winter_gain((0.30, 0.02), (0.15, 0.02))
    assert IMG.winter_gain((0.40, 0.02), (0.10, 0.02))
    # a snowfield the fallback has too, its shade lilac (not counted as
    # shaded snow): the same snow in other light (+66+014, 16512_35440)
    assert not IMG.winter_gain((0.169, 0.150), (0.145, 0.001))


def test_ring_field_matches_ground_colour():
    (h, w) = (3, 3)
    own = numpy.asarray(textured(GROUND, h * N, seed=4), dtype=numpy.float32)
    own[N:2 * N, N:2 * N] = 230   # the snow block in the middle
    alt = numpy.asarray(textured((110, 100, 80), h * N, seed=5),
                        dtype=numpy.float32)
    block = numpy.zeros((h, w), dtype=bool)
    block[1, 1] = True
    out = IMG.ring_field(own, alt, block, numpy.ones((h, w), dtype=bool))
    centre = out[N:2 * N, N:2 * N].reshape(-1, 3).mean(axis=0)
    assert numpy.abs(centre - numpy.array(GROUND)).max() < 4
    # the alternative's detail is kept
    assert out[N:2 * N, N:2 * N].std() > 8


def _ring_case(odd_own, odd_alt, noise=12):
    """3x3 pieces, the block in the middle, ground around it except the
    right column (odd_own in own, odd_alt in alt); the block's colour."""
    own = numpy.asarray(textured(GROUND, 3 * N, seed=4), dtype=numpy.float32)
    alt = numpy.asarray(textured((110, 100, 80), 3 * N, seed=5),
                        dtype=numpy.float32)
    own[:, 2 * N:] = numpy.asarray(textured(odd_own, N, seed=6,
                                            noise=noise)).astype(
        numpy.float32)[None, ...].repeat(3, 0).reshape(3 * N, N, 3)
    alt[:, 2 * N:] = numpy.asarray(textured(odd_alt, N, seed=7,
                                            noise=noise)).astype(
        numpy.float32)[None, ...].repeat(3, 0).reshape(3 * N, N, 3)
    own[N:2 * N, N:2 * N] = 230
    block = numpy.zeros((3, 3), dtype=bool)
    block[1, 1] = True
    out = IMG.ring_field(own, alt, block, numpy.ones((3, 3), dtype=bool))
    return out[N:2 * N, N:2 * N].reshape(-1, 3).mean(axis=0)


def test_ring_field_leaves_water_out():
    # GO2's lake navy, the fallback's teal: their difference is no colour
    # shift of the ground (it made swapped land pink at a lake, +66+014)
    centre = _ring_case((25, 35, 60), (25, 83, 72), noise=1)
    assert numpy.abs(centre - numpy.array(GROUND)).max() < 6


def test_snowy_forest_is_not_water():
    # dark cells of a snowy forest have the colour of Arc's teal lake but
    # the detail of trees (+66+014: a spread of 23-32 against about 1)
    lake = textured((25, 83, 72), N, noise=1)
    trees = textured((44, 68, 67), N, noise=30)
    land = textured((70, 80, 50), N, noise=30)
    assert IMG.other_water(trees, land) == 0
    assert IMG.other_water(lake, land) == 1


def test_ring_field_leaves_shaded_snow_out():
    centre = _ring_case((130, 140, 150), (70, 75, 60))
    assert numpy.abs(centre - numpy.array(GROUND)).max() < 6


def test_ring_field_needs_ground():
    own = numpy.full((2 * N, 2 * N, 3), 230, dtype=numpy.float32)
    block = numpy.zeros((2, 2), dtype=bool)
    block[0, 0] = True
    assert IMG.ring_field(own, own.copy(), block,
                          numpy.ones((2, 2), dtype=bool)) is None


@pytest.fixture
def pieces(monkeypatch):
    """Providers T (own), A, B with N px pieces; alt[code](x, y) = the piece
    a fallback has (None: no image); asked = (code, x, y) requested."""
    alt = {}
    asked = []

    def get(zl, x, y, prov, session, report=None, fallback=True,
            max_down_sample=None):
        assert fallback is False and max_down_sample == 0
        asked.append((prov["code"], x, y))
        f = alt.get(prov["code"])  # a provider not set has no image
        im = f(x, y) if f else None
        if im is None:
            return (0, Image.new("RGB", (N, N), "white"))
        return (1, im)

    monkeypatch.setattr(IMG, "get_wmts_image", get)
    monkeypatch.setattr(IMG, "providers_dict",
                        {c: provider(c, tile_size=N) for c in "TAB"})
    monkeypatch.setattr(IMG, "imagery_fallback", ["A", "B"])
    return (alt, asked)


BOX = (1600, 3200, 1616, 3216)
BLOCK = [(5, 5), (5, 6), (6, 5)]


def texture_with_block():
    im = textured(GROUND, 16 * N)
    for (r, c) in BLOCK:
        im.paste(textured(SNOW, N, seed=r * 16 + c), (c * N, r * N))
    return im


def summer(x, y):
    return textured((100, 95, 75), N, seed=x * 7 + y, noise=30)


def winter(x, y):
    return textured(SNOW, N, seed=x * 7 + y)


def test_block_taken_and_matched(pieces):
    (alt, asked) = pieces
    alt["A"] = summer
    im = texture_with_block()
    used = IMG._snow_free_pieces(im, BOX, 16, IMG.providers_dict["T"])
    assert used == {"A": 3}
    g = IMG.piece_snow(im)
    assert all(g[q] < 0.05 for q in BLOCK)
    got = numpy.asarray(im.crop((5 * N, 5 * N, 6 * N, 6 * N)),
                        dtype=numpy.float32).reshape(-1, 3).mean(axis=0)
    assert numpy.abs(got - numpy.array(GROUND)).max() < 6
    # the ground around the block is the texture's own
    ring = numpy.asarray(im.crop((4 * N, 4 * N, 5 * N, 5 * N)),
                         dtype=numpy.float32)
    assert numpy.array_equal(
        ring, numpy.asarray(textured(GROUND, 16 * N).crop(
            (4 * N, 4 * N, 5 * N, 5 * N)), dtype=numpy.float32))


def test_sliver_in_neighbour_taken_too(pieces):
    (alt, asked) = pieces
    alt["A"] = summer
    im = texture_with_block()
    # the capture reaches 2 px into the piece right of (5, 6)
    im.paste(textured(SNOW, N, seed=9).crop((0, 0, 2, N)), (7 * N, 5 * N))
    assert IMG.piece_snow(im)[5, 7] < IMG.PIECE_SNOW_MIN
    assert IMG._snow_free_pieces(im, BOX, 16, IMG.providers_dict["T"]) \
        == {"A": 4}
    assert IMG.snow_share(im.crop((7 * N, 5 * N, 8 * N, 6 * N))) == 0


def test_piece_with_other_water_left(pieces):
    # the fallback's piece (5, 6) shows water where the texture has none
    # (a reservoir at another level: a pale beach and shallows in the lake
    # of +66+014): that piece stays the texture's own, the rest is taken
    (alt, asked) = pieces

    def wet(x, y):
        im = summer(x, y)
        if (x, y) == (1606, 3205):
            im.paste(textured((25, 35, 60), N, seed=3, noise=4).crop(
                (0, 0, N // 2, N)), (0, 0))
        return im
    alt["A"] = wet
    im = texture_with_block()
    assert IMG._snow_free_pieces(im, BOX, 16, IMG.providers_dict["T"]) \
        == {"A": 2}
    g = IMG.piece_snow(im)
    assert g[5, 5] < 0.05 and g[6, 5] < 0.05 and g[5, 6] > 0.5


def test_second_fallback_when_first_snowy(pieces):
    (alt, asked) = pieces
    (alt["A"], alt["B"]) = (winter, summer)
    assert IMG._snow_free_pieces(texture_with_block(), BOX, 16,
                                 IMG.providers_dict["T"]) == {"B": 3}


def test_least_white_fallback_taken(pieces):
    # A passes but has a cloud on one piece of the block; B is clear
    (alt, asked) = pieces
    alt["A"] = lambda x, y: winter(x, y) if (x, y) == (1605, 3205) \
        else summer(x, y)
    alt["B"] = summer
    im = texture_with_block()
    assert IMG._snow_free_pieces(im, BOX, 16, IMG.providers_dict["T"]) \
        == {"B": 3}
    assert all(IMG.piece_snow(im)[q] < 0.05 for q in BLOCK)


@pytest.mark.parametrize("piece", [
    lambda x, y: Image.new("RGB", (N, N), (100, 95, 75)),   # no detail
    lambda x, y: None if (x, y) == (1605, 3206) else summer(x, y),  # a hole
])
def test_incomplete_or_blurred_refused(pieces, piece):
    (alt, asked) = pieces
    (alt["A"], alt["B"]) = (piece, piece)
    im = texture_with_block()
    before = im.tobytes()
    assert IMG._snow_free_pieces(im, BOX, 16, IMG.providers_dict["T"]) == {}
    assert im.tobytes() == before


def test_snowy_texture_asks_nothing(pieces):
    (alt, asked) = pieces
    (alt["A"], alt["B"]) = (summer, summer)
    assert IMG._snow_free_pieces(textured(SNOW, 16 * N), BOX, 16,
                                 IMG.providers_dict["T"]) == {}
    assert asked == []


def test_download_notes_pieces(pieces, tmp_path, monkeypatch):
    (alt, asked) = pieces
    alt["A"] = summer
    monkeypatch.setattr(
        IMG, "build_texture_from_tilbox",
        lambda tilbox, zl, prov, progress=None, report=None:
        (1, texture_with_block()))
    monkeypatch.setattr(IMG, "snow_free_imagery", True)
    monkeypatch.setattr(IMG, "snow_free_imgs", {})
    monkeypatch.setattr(IMG, "snow_free_pieces", {})
    d = tmp_path / "+60+010" / "+66+014" / "GO2_16"
    assert IMG.download_jpeg_ortho(str(d), "x.jpg", 1600, 3200, 16, "T")
    assert IMG.snow_free_imgs == {}   # the texture as a whole is not snowy
    assert IMG.snow_free_pieces == {"+66+014": {"x.jpg": {"A": 3}}}


def test_note(monkeypatch):
    lines = []
    monkeypatch.setattr(TILE.UI, "lvprint", lambda *a: lines.append(a))

    class T:
        lat, lon = 66, 14
    TILE._note_snow_free_pieces(T, {})
    assert lines == []
    TILE._note_snow_free_pieces(T, {"b.jpg": {"BI": 3},
                                    "a.jpg": {"Arc": 2, "BI": 1}})
    text = " ".join(map(str, lines[0]))
    assert "6 snowy piece(s) in 2 texture(s)" in text
    assert "Arc, BI" in text and "a.jpg" in text
