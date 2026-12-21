"""Grey placeholders (#207): GO2's grey-white grain pieces on water (on land
too where no snow falls) are found, real white (grey-white four levels lower
too) is left, and the pieces are taken from the imagery_fallback providers
that have them clean at the same level, colour matched on the water around.
"""
import numpy
from PIL import Image
import pytest

import O4_Grey_Pieces as GREY
import O4_Imagery_Utils as IMG
import O4_Tile_Utils as TILE
from test_imagery_fallback import provider
from test_snow_free_imagery import SNOW, textured

N = 64  # px per piece in these tests
SEA = (40, 160, 170)
BLOCK = [(5, 5), (5, 6), (6, 5), (6, 6), (7, 5), (7, 6)]


def grain(size, seed=0, level=205.0, noise=35.0):
    """GO2's placeholder: grey-white, grainy pixel by pixel."""
    rnd = numpy.random.default_rng(seed)
    g = level + rnd.normal(0, noise, (size, size))
    return Image.fromarray(numpy.repeat(g[..., None], 3, 2).clip(0, 255)
                           .astype(numpy.uint8))


def sea(size, seed=0, rgb=SEA):
    return textured(rgb, size, seed=seed, noise=3)


def arr(im):
    return numpy.asarray(im.convert("RGB"), dtype=numpy.float32)


def texture(block=BLOCK):
    im = sea(16 * N)
    for (r, c) in block:
        im.paste(grain(N, seed=r * 16 + c), (c * N, r * N))
    return im


WET = numpy.ones((256, 256), dtype=numpy.float32)
DRY = numpy.zeros((256, 256), dtype=numpy.float32)


def test_grain_blocks_find_grey_grain_only():
    assert GREY.grain_blocks(arr(grain(N))).all()
    assert not GREY.grain_blocks(arr(sea(N))).any()
    # smooth snow is grey-white but not grainy
    assert not GREY.grain_blocks(arr(textured(SNOW, N, noise=3))).any()
    # grain in colour is not grey
    assert not GREY.grain_blocks(arr(textured(SEA, N, noise=35))).any()


def test_scale_ratio_tells_pixel_grain_from_coarser_texture():
    g = numpy.random.default_rng(1).normal(0, 30, (N, N))
    assert GREY.scale_ratio(g) < GREY.SCALE_MAX
    # detail 2 px wide (glint, waves): far more of it at half resolution
    coarse = numpy.repeat(numpy.repeat(
        numpy.random.default_rng(2).normal(0, 30, (N // 2, N // 2)), 2, 0),
        2, 1) + numpy.random.default_rng(3).normal(0, 5, (N, N))
    assert GREY.scale_ratio(coarse) > GREY.SCALE_MAX


def take_of(block):
    m = numpy.zeros((16, 16), dtype=bool)
    for q in block:
        m[q] = True
    return m


def test_placeholder_on_water_found():
    take = GREY.placeholder_pieces(arr(texture()), WET, arr(sea(256)))
    assert (take == take_of(BLOCK)).all()


def test_white_four_levels_lower_is_real_white():
    # sea ice, a glacier front, a salt pan: white at the lower level too
    ref = textured(SNOW, 256, noise=3)
    assert not GREY.placeholder_pieces(arr(texture()), WET, arr(ref)).any()


def test_land_only_with_land_too():
    a = arr(texture())
    ref = arr(sea(256))
    assert not GREY.placeholder_pieces(a, DRY, ref).any()
    assert (GREY.placeholder_pieces(a, DRY, ref, land_too=True)
            == take_of(BLOCK)).all()


def test_nothing_without_reference_or_water():
    a = arr(texture())
    assert not GREY.placeholder_pieces(a, WET, None).any()
    assert not GREY.placeholder_pieces(a, None, arr(sea(256))).any()


def test_pale_or_grainy_neighbour_joins_a_lone_one_does_not():
    im = texture()
    # beside the block: half its piece grain (no core alone)
    half = grain(N, seed=98).crop((0, 0, N, N // 2))
    im.paste(half, (7 * N, 5 * N))
    # far away, alone: the same
    im.paste(half, (12 * N, 12 * N))
    take = GREY.placeholder_pieces(arr(im), WET, arr(sea(256)))
    assert take[5, 7] and not take[12, 12]


def test_components():
    m = take_of([(0, 0), (0, 1), (1, 1), (3, 3)])
    assert sorted(GREY.components(m)) == [[(0, 0), (0, 1), (1, 1)],
                                          [(3, 3)]]


def test_paste_mask_covers_the_block_and_its_edge_grain_only():
    own = sea(3 * N)
    own.paste(grain(N), (N, N))
    # the placeholder reaches 8 px into the piece on its right
    own.paste(grain(N).crop((0, 0, 8, N)), (2 * N, N))
    block = numpy.zeros((3, 3), dtype=bool)
    block[1, 1] = True
    have = numpy.ones((3, 3), dtype=bool)
    m = GREY.paste_mask(arr(own), block, have)
    assert m[N + 8:2 * N - 8, N + 8:2 * N - 8].min() > 0.99
    assert m[N + 8:2 * N - 8, 2 * N:2 * N + 6].min() > 0.9  # the edge grain
    assert m[:8, :8].max() == 0  # the far corner of the ring
    have[1, 2] = False
    m = GREY.paste_mask(arr(own), block, have)
    assert m[N:2 * N, 2 * N:].max() == 0


@pytest.fixture
def pieces(monkeypatch):
    """Providers T (own), A, B with N px pieces; alt[code](x, y) = a piece
    (None: no image); ref["im"]: T's image at lower levels, ref[zl] at
    that one; asked: (code, x, y, zl) requested."""
    alt = {}
    asked = []
    ref = {"im": sea(N)}

    def get(zl, x, y, prov, session, report=None, fallback=True,
            max_down_sample=None):
        assert fallback is False and max_down_sample == 0
        asked.append((prov["code"], x, y, zl))
        if prov["code"] == "T":
            assert zl == 12
            return (1, ref["im"])
        f = alt.get(prov["code"])
        im = f(x, y) if f else None
        if im is None:
            return (0, Image.new("RGB", (N, N), "white"))
        return (1, im)

    monkeypatch.setattr(IMG, "get_wmts_image", get)
    monkeypatch.setattr(IMG, "providers_dict",
                        {c: provider(c, tile_size=N) for c in "TAB"})
    monkeypatch.setattr(IMG, "imagery_fallback", ["A", "B"])
    return (alt, asked, ref)


# 18 N, like Anegada: washed-out pieces are looked for there (#234)
BOX = (1600, 29440, 1616, 29456)


def other_sea(x, y):
    return textured((50, 150, 175), N, seed=x * 7 + y, noise=8)


def test_placeholder_taken_and_matched(pieces):
    (alt, asked, _) = pieces
    alt["A"] = other_sea
    im = texture()
    before = arr(im)
    used = IMG._grey_pieces(im, BOX, 16, IMG.providers_dict["T"], WET)
    assert used == {"A": 6}
    after = arr(im)
    assert not GREY.grain_blocks(after).any()
    # matched to the sea around it, not A's own blue
    block = after[5 * N:8 * N, 5 * N:7 * N].reshape(-1, 3).mean(axis=0)
    assert numpy.abs(block - numpy.array(SEA)).max() < 6
    # far from it nothing moved
    assert (after[:3 * N, :3 * N] == before[:3 * N, :3 * N]).all()


def test_texture_without_grain_asks_nothing(pieces):
    (alt, asked, _) = pieces
    alt["A"] = other_sea
    assert IMG._grey_pieces(sea(16 * N), BOX, 16, IMG.providers_dict["T"],
                            WET) == {}
    assert asked == []


def test_no_mesh_no_change(pieces):
    (alt, asked, _) = pieces
    alt["A"] = other_sea
    assert IMG._grey_pieces(texture(), BOX, 16, IMG.providers_dict["T"],
                            None) == {}
    assert asked == []


def test_real_white_left(pieces):
    (alt, _, ref) = pieces
    alt["A"] = other_sea
    ref["im"] = textured(SNOW, N, noise=3)
    im = texture()
    assert IMG._grey_pieces(im, BOX, 16, IMG.providers_dict["T"], WET) == {}
    assert GREY.grain_blocks(arr(im)).any()


def test_grainy_fallback_refused_next_one_taken(pieces):
    (alt, _, _) = pieces
    alt["A"] = lambda x, y: grain(N, seed=x + y)
    alt["B"] = other_sea
    assert IMG._grey_pieces(texture(), BOX, 16, IMG.providers_dict["T"],
                            WET) == {"B": 6}


def test_pieces_one_fallback_lacks_come_from_the_next(pieces):
    (alt, _, _) = pieces
    (x0, y0) = BOX[:2]
    alt["A"] = lambda x, y: other_sea(x, y) if y - y0 < 7 else None
    alt["B"] = lambda x, y: other_sea(x, y) if y - y0 >= 7 else None
    im = texture()
    assert IMG._grey_pieces(im, BOX, 16, IMG.providers_dict["T"], WET) \
        == {"A": 4, "B": 2}
    assert not GREY.grain_blocks(arr(im)).any()


def cloudy_sea(x, y):
    """other_sea with a smooth white cloud over 40% of the piece."""
    im = other_sea(x, y)
    im.paste(textured((235, 236, 238), 40, seed=x + y, noise=2), (12, 12))
    return im


def test_clear_fallback_before_one_with_more_pieces_and_a_cloud(pieces):
    # the least white first (2026-12-17 review): A has every piece but a
    # cloud on each; B is clear but lacks the bottom row, which then comes
    # from A
    (alt, _, _) = pieces
    (x0, y0) = BOX[:2]
    alt["A"] = cloudy_sea
    alt["B"] = lambda x, y: other_sea(x, y) if y - y0 < 7 else None
    assert IMG._grey_pieces(texture(), BOX, 16, IMG.providers_dict["T"],
                            WET) == {"B": 4, "A": 2}


def test_no_fallback_leaves_it(pieces):
    im = texture()
    before = arr(im)
    assert IMG._grey_pieces(im, BOX, 16, IMG.providers_dict["T"], WET) == {}
    assert (arr(im) == before).all()


def test_ring_field_keeps_water_when_asked():
    own = arr(sea(3 * N, rgb=(20, 70, 110)))  # water by water_cells
    block = numpy.zeros((3, 3), dtype=bool)
    block[1, 1] = True
    have = numpy.ones((3, 3), dtype=bool)
    alt = own + 10
    assert IMG.ring_field(own, alt, block, have) is None
    out = IMG.ring_field(own, alt, block, have, keep_water=True)
    assert numpy.abs(out - own).mean() < 1


def test_grey_water_needs_the_mesh(monkeypatch):
    monkeypatch.setattr(IMG.CF, "all_water", {})
    assert IMG.grey_water("+18-065", 0, 0, 16) is None
    monkeypatch.setattr(IMG.CF, "all_water",
                        {"+18-065": numpy.zeros((0, 3, 2))})
    w = IMG.grey_water("+18-065", 0, 0, 16)
    assert w.shape == (256, 256) and not w.any()


def test_recorded_and_noted(monkeypatch):
    monkeypatch.setattr(IMG, "downloaded_imgs", {"+18-065": {"a.jpg"}})
    monkeypatch.setattr(IMG, "grey_pieces", {"+18-065": {"a.jpg": {"A": 3}}})
    assert TILE.imagery_entries("+18-065") == {"a": {"grey_pieces":
                                                     {"A": 3}}}
    said = []
    monkeypatch.setattr(TILE.UI, "lvprint", lambda *a: said.append(a))

    class Tile:
        lat, lon = 18, -65
    TILE._note_grey_pieces(Tile, IMG.grey_pieces["+18-065"])
    assert said and "grey_placeholders" in " ".join(map(str, said[0]))


def test_setting_is_off_by_default():
    import O4_Cfg_Vars as CFG
    assert CFG.cfg_vars["grey_placeholders"]["default"] is False
    assert IMG.grey_placeholders is False


def glint(size, seed=0):
    """Bright grey sea glint: grain that goes on over a few pixels."""
    rnd = numpy.random.default_rng(seed)
    g = rnd.normal(0, 35, (size + 2, size + 2))
    g = (g[:-2, :-2] + g[1:-1, 1:-1] + g[2:, 2:]) / 3 * 1.6 + 205
    return Image.fromarray(numpy.repeat(g[..., None], 3, 2).clip(0, 255)
                           .astype(numpy.uint8))


def test_grain_corr_tells_noise_from_glint():
    assert GREY.grain_corr(arr(grain(N)) @ GREY.LUMA) < GREY.CORR_MAX
    assert GREY.grain_corr(arr(glint(N)) @ GREY.LUMA) > GREY.CORR_MAX


def test_glint_is_no_placeholder():
    im = sea(16 * N)
    for (r, c) in BLOCK:
        im.paste(glint(N, seed=r * 16 + c), (c * N, r * N))
    assert GREY.grain_blocks(arr(im)).any()
    assert not GREY.placeholder_pieces(arr(im), WET, arr(sea(256))).any()


def enlarged(x, y):
    """A lower level enlarged: coarse contrast, no fine detail."""
    return textured((50, 150, 175), 4, seed=x + y, noise=40).resize(
        (N, N), Image.Resampling.BILINEAR)


def test_enlarged_fallback_when_nothing_better(pieces):
    (alt, _, _) = pieces
    (x0, y0) = BOX[:2]
    alt["A"] = enlarged
    alt["B"] = lambda x, y: other_sea(x, y) if y - y0 < 7 else None
    im = texture()
    # B's real pieces first, A's enlarged ones only for the rest
    assert IMG._grey_pieces(im, BOX, 16, IMG.providers_dict["T"], WET) \
        == {"B": 4, "A": 2}
    assert not GREY.grain_blocks(arr(im)).any()


def test_enlarged_fallback_refused_calm_sea_taken(pieces):
    (alt, _, _) = pieces
    alt["A"] = enlarged
    alt["B"] = lambda x, y: Image.new("RGB", (N, N), (50, 150, 175))
    assert IMG._grey_pieces(texture(), BOX, 16, IMG.providers_dict["T"],
                            WET) == {"B": 6}


def test_ring_field_keep_water_leaves_pale_grey_out():
    own = arr(sea(3 * N, rgb=(20, 70, 110)))
    own[:, :N] = 175  # the placeholder's grey beside it
    block = numpy.zeros((3, 3), dtype=bool)
    block[1, 1] = True
    have = numpy.ones((3, 3), dtype=bool)
    out = IMG.ring_field(own, own + 10, block, have, keep_water=True)
    # matched on the navy sea only: shifted back by its 10
    assert numpy.abs(out[N:2 * N, N:2 * N] - own[N:2 * N, N:2 * N]).mean() \
        < 1
