"""Colour field (#180): each texture's colour is drawn toward a reference
(EOX's Sentinel-2 mosaic) at a coarse scale, keeping its own detail; snow,
ice and cloud are neither compared nor recoloured."""
import math
import types

import numpy
from PIL import Image
import pytest

import O4_Colour_Field as CF
import O4_Geo_Utils as GEO
import O4_Imagery_Utils as IMG

S = 512  # texture size in these tests


def ground(rgb, size=S, seed=1, amp=20):
    """A texture of colour rgb with fine detail (noise of +-amp)."""
    rnd = numpy.random.default_rng(seed).uniform(-amp, amp, (size, size, 1))
    a = numpy.clip(numpy.array(rgb, dtype=float) + rnd, 0, 255)
    return Image.fromarray(a.round().astype(numpy.uint8))


def block_lab(image, blocks=CF.BLOCKS):
    lab = CF.to_lab(numpy.asarray(image.convert("RGB").resize(
        (256, 256), Image.Resampling.BOX)))
    return CF.block_medians(lab, blocks)


def test_lab_round_trip():
    rgb = numpy.random.default_rng(0).uniform(0, 255, (50, 3))
    assert numpy.abs(CF.from_lab(CF.to_lab(rgb)) - rgb).max() < 0.1


def test_cast_taken_from_the_reference_detail_kept():
    own = ground((90, 110, 115))       # GO2's blue cast
    ref = ground((95, 105, 80), size=256, amp=0)
    out = CF.apply(own, ref)
    (o, r) = (block_lab(out), block_lab(ref))
    assert numpy.abs(o[..., 1:] - r[..., 1:]).max() < 1.5
    # lightness: LIGHT_SHARE of the way
    (lo, lr) = (block_lab(own)[..., 0].mean(), r[..., 0].mean())
    assert abs(o[..., 0].mean() - (lo + CF.LIGHT_SHARE * (lr - lo))) < 1
    # the detail is the own image's, pixel by pixel
    (a, b) = (numpy.asarray(own, float), numpy.asarray(out, float))
    hp = lambda x: x - x.mean(axis=(0, 1))
    assert numpy.corrcoef(hp(a).ravel(), hp(b).ravel())[0, 1] > 0.98
    assert out.size == own.size and out.mode == "RGB"


def test_one_colour_across_textures_of_different_tints():
    ref = ground((95, 105, 80), size=256, amp=0)
    outs = [block_lab(CF.apply(ground(c, seed=i), ref)) for (i, c) in
            enumerate([(105, 100, 112), (100, 112, 70), (90, 110, 115)])]
    for o in outs[1:]:
        assert numpy.abs(o[..., 1:] - outs[0][..., 1:]).max() < 1.5


def test_snow_in_the_reference_is_not_compared():
    own = ground((90, 110, 115))
    ref = numpy.asarray(ground((95, 105, 80), size=256, amp=0)).copy()
    ref[96:160, 96:160] = 250                  # a late snow patch
    out = CF.apply(own, Image.fromarray(ref))
    o = block_lab(out)
    # the snow patch's blocks take the ground around's correction, not white
    assert abs(o[7, 7, 0] - o[2, 2, 0]) < 2
    assert numpy.abs(o[7, 7, 1:] - o[2, 2, 1:]).max() < 1.5


def test_bright_pixels_keep_their_colour():
    own = numpy.asarray(ground((90, 110, 115))).copy()
    own[200:260, 200:260] = (245, 248, 250)     # snow in the texture
    ref = ground((95, 105, 80), size=256, amp=0)
    out = numpy.asarray(CF.apply(Image.fromarray(own), ref))
    assert numpy.abs(out[210:250, 210:250].astype(int)
                     - own[210:250, 210:250]).max() <= 2


def test_a_pale_capture_of_sand_is_no_square_among_darker_ones():
    """#294: bright sand was protected like snow, and only half of the
    lightness was corrected (Dubai)."""
    ref = ground((190, 130, 85), size=256, amp=0)
    light = [block_lab(CF.apply(ground(c, amp=5), ref))[..., 0].mean()
             for c in ((240, 178, 140), (185, 125, 80))]
    assert abs(light[0] - light[1]) < 5  # 19 apart before the correction


def test_nothing_to_compare():
    assert CF.apply(ground((250, 250, 250), amp=2),
                    ground((95, 105, 80), size=256, amp=0)) is None


@pytest.fixture
def eox(monkeypatch):
    monkeypatch.setitem(IMG.providers_dict, "EOX", {
        "code": "EOX", "imagery_dir": "grouped", "max_zl": "14",
        "request_type": "tms", "grid_type": "webmercator"})
    asked = []

    def fake(zl, x, y, provider, session, **kw):
        assert kw == {"fallback": False, "max_down_sample": 0}
        asked.append((zl, x, y))
        return (True, ground((95, 105, 80), size=256, amp=0))
    monkeypatch.setattr(IMG, "get_wmts_image", fake)
    return asked


TILE = types.SimpleNamespace(lat=66, lon=14)


def test_reference_downloaded_once_then_from_disk(eox):
    im = IMG.colour_reference(TILE, 16 * 1100, 16 * 2000, 16)
    assert im.size == (256, 256) and eox == [(12, 1100, 2000)]
    im = IMG.colour_reference(TILE, 16 * 1100, 16 * 2000, 16)
    assert im.size == (256, 256) and len(eox) == 1


def test_reference_above_max_zl_is_cropped(eox):
    # ZL20: zoomlevel - 4 = 16 > EOX's 14: a quarter of the ZL14 piece
    (x, y) = (64 * 1000 + 16, 64 * 2000 + 32)
    im = IMG.colour_reference(TILE, x, y, 20)
    assert eox == [(14, 1000, 2000)] and im.size == (64, 64)


def test_colour_field_off_on_and_without_reference(eox, monkeypatch):
    img = ground((90, 110, 115)).convert("RGBA")
    monkeypatch.setattr(IMG, "colour_field", False)
    assert IMG._colour_field(TILE, img, 16 * 1100, 16 * 2000, 16) is img
    monkeypatch.setattr(IMG, "colour_field", True)
    out = IMG._colour_field(TILE, img, 16 * 1100, 16 * 2000, 16)
    assert out is not img and out.mode == "RGBA"
    monkeypatch.setattr(IMG, "get_wmts_image",
                        lambda *a, **k: (False, Image.new("RGB", (256, 256))))
    with pytest.raises(OSError):
        IMG._colour_field(TILE, img, 16 * 1101, 16 * 2000, 16)


def test_other_ground_is_not_compared():
    # GO2 has water where the reference has a dry bank (a reservoir at
    # another level): that block is not compared, the ground around it
    # (no cast here) gives it no correction
    own = numpy.asarray(ground((95, 105, 80))).copy()
    own[160:192, 160:192] = (20, 40, 70)
    ref = ground((95, 105, 80), size=256, amp=0)
    out = numpy.asarray(CF.apply(Image.fromarray(own), ref)).astype(int)
    assert numpy.abs(out[165:187, 165:187] - own[165:187, 165:187]).max() <= 3


# Lake fade (#181)

def lake_scene(size=1024):
    """A texture: land left, a lake right of x = size / 4 with GO2 capture
    pieces (two tones) and a placeholder stripe; the reference's water is
    one colour."""
    a = numpy.asarray(ground((60, 90, 50), size=size)).copy()
    a[:, size // 4:] = (60, 150, 150)
    a[: size // 2, size // 2:] = (75, 165, 160)      # a lighter capture
    a[700:710, 600:900] = (70, 160, 160)  # "(c) Google" text, faint as in GO2
    water = numpy.zeros((256, 256), numpy.float32)
    water[:, 64:] = 1
    colour = numpy.zeros((256, 256, 3), numpy.float32)
    colour[:] = (55, 140, 145)
    return (Image.fromarray(a), colour, water)


def test_lake_fade_removes_capture_pieces_keeps_the_shore():
    (im, colour, water) = lake_scene()
    out = numpy.asarray(CF.lake_fade(im, colour, water, 4.0)).astype(int)
    # far from the shore (x = 256; 4 m per px): one colour, the reference's
    far = out[:, 600:]
    assert numpy.abs(far[100] - far[900]).max() <= 2      # pieces gone
    assert numpy.abs(out[705, 700] - out[600, 700]).max() <= 2  # text gone
    assert numpy.abs(out[300, 800] - (55, 140, 145)).max() <= 3
    # within SHORE_KEEP_M of the shore the photo stays
    a = numpy.asarray(im).astype(int)
    assert numpy.abs(out[300, 262] - a[300, 262]).max() <= 3
    # land untouched
    assert (out[:, :250] == a[:, :250]).all()


def test_lake_fade_keeps_sand_bars():
    (im, colour, water) = lake_scene()
    a = numpy.asarray(im).copy()
    a[300:340, 700:800] = (200, 190, 160)              # a sand bar
    out = numpy.asarray(CF.lake_fade(Image.fromarray(a), colour, water, 4.0))
    assert numpy.abs(out[320, 750].astype(int) - a[320, 750]).max() <= 6


def test_water_raster():
    # one triangle covering the texture's west half, in lon/lat
    (lat0, lon0) = (66.0, 14.0)
    (x, y) = GEO.wgs84_to_orthogrid(lat0, lon0, 16)
    (la, lo) = GEO.gtile_to_wgs84(x, y, 16)
    (la1, lo1) = GEO.gtile_to_wgs84(x + 16, y + 16, 16)
    tris = numpy.array([[[lo - 1e-3, la + 1e-3], [lo + (lo1 - lo) / 2, la + 1e-3],
                         [lo + (lo1 - lo) / 2, la1 - 1e-3]]])
    w = CF.water_raster(tris, x, y, 16, 256)
    assert w[5, 10] == 1 and w[5, 200] == 0
    far = tris + (0.5, 0)
    assert CF.water_raster(far, x, y, 16, 256) is None
    assert CF.water_raster(None, x, y, 16, 256) is None


def test_inland_water_from_the_dsf_build():
    nodes = numpy.zeros(5 * 4)
    nodes[0::5] = (14.0, 14.1, 14.0, 14.1)
    nodes[1::5] = (66.0, 66.0, 66.1, 66.1)
    CF.set_inland_water("+66+014", nodes, numpy.array([0, 1, 2, 1, 3, 2]),
                        numpy.array([1, 0]))
    t = CF.inland_water.pop("+66+014")
    assert t.shape == (1, 3, 2) and t[0, 1].tolist() == [14.1, 66.0]


def test_lake_fade_off_or_without_triangles(eox, monkeypatch):
    img = ground((60, 150, 150))
    monkeypatch.setattr(IMG, "lake_fade", False)
    assert IMG._lake_fade(TILE, img, 16 * 1100, 16 * 2000, 16) is img
    monkeypatch.setattr(IMG, "lake_fade", True)
    monkeypatch.setattr(CF, "inland_water", {})
    assert IMG._lake_fade(TILE, img, 16 * 1100, 16 * 2000, 16) is img
    assert eox == []           # no download without water


def test_water_colour_holds_blobs_and_matches_across_textures():
    # 4 reference pieces in a row (64 px each, 1 m per texture px: 64 m per
    # reference px, as EOX's at ZL16 at 66 N), all water, with a dark
    # mountain shadow of ~400 m in the second
    n = 64
    ref = numpy.zeros((3 * n, 4 * n, 3), numpy.uint8)
    ref[:] = (55, 140, 145)
    ref[90:96, 100:106] = (25, 80, 90)
    water = numpy.ones((3 * n, 3 * n), numpy.float32)
    cols = [CF.water_colour(Image.fromarray(ref[:, i * n:(i + 3) * n]),
                            water, 1.0)[0] for i in (0, 1)]
    for c in cols:
        # a 60-level shadow: at most the hold and its share of the wide mean
        assert numpy.abs(c - (55, 140, 145)).max() <= CF.WATER_HOLD + 2
    # the texture of piece 1 and the one of piece 2 meet at one colour
    assert numpy.abs(cols[0][:, -1] - cols[1][:, 0]).max() < 1


def test_water_goes_on_past_the_tile_border():
    # a texture across the tile's west border (14 E): the mesh has water
    # only east of it, the lake goes on west of it
    n = 2 ** 16
    xb = (14 / 360 + 0.5) * n
    x = int(xb) // 16 * 16
    y = int((1 - math.log(math.tan(math.radians(66.4))
                          + 1 / math.cos(math.radians(66.4))) / math.pi)
            / 2 * n) // 16 * 16
    a = numpy.zeros((256, 256), numpy.float32)
    edge = math.ceil((xb - x) * 16)
    a[:, edge:] = 1
    b = CF.beyond_tile(a, 66, 14, x, y, 16, 16)
    assert b.min() == 1
    # inside the tile nothing changes
    a[:, 200:] = 0
    assert (CF.beyond_tile(a, 66, 14, x, y, 16, 16)[:, edge:]
            == a[:, edge:]).all()


def test_lake_fade_water_around_the_texture():
    # all water: with the ground around it known to be water too, the
    # texture's border is no shore
    a = numpy.zeros((256, 256, 3), numpy.uint8)
    a[:] = (90, 120, 110)
    colour = numpy.zeros((64, 64, 3), numpy.float32)
    colour[:] = (55, 140, 145)
    water = numpy.ones((256 + 2 * 32, 256 + 2 * 32), numpy.float32)
    out = numpy.asarray(CF.lake_fade(Image.fromarray(a), colour, water,
                                     4.0, margin=32)).astype(int)
    assert numpy.abs(out - (55, 140, 145)).max() <= 2
    # land beyond the east border: the photo stays along it
    water[:, -32:] = 0
    out = numpy.asarray(CF.lake_fade(Image.fromarray(a), colour, water,
                                     4.0, margin=32)).astype(int)
    assert numpy.abs(out[:, -1] - (90, 120, 110)).max() <= 2
    assert numpy.abs(out[:, 0] - (55, 140, 145)).max() <= 2


def test_water_colour_unknown_far_from_open_water():
    # open water only in the left column of pieces; a thin channel elsewhere
    n = 64
    ref = numpy.zeros((3 * n, 3 * n, 3), numpy.uint8)
    ref[:] = (90, 110, 60)
    ref[:, :n] = (55, 140, 145)
    water = numpy.zeros((3 * n, 3 * n), numpy.float32)
    water[:, :n] = 1
    water[:, 2 * n + 30:2 * n + 32] = 1
    (colour, known) = CF.water_colour(Image.fromarray(ref), water, 4.0)
    # never the dark average of almost no water
    assert colour.min() > 40
    assert known[:, 0].min() == 1
    assert known[:, -1].max() < 0.5
    # where it is not known the photo stays
    a = numpy.zeros((256, 256, 3), numpy.uint8)
    a[:] = (90, 120, 110)
    w = numpy.ones((256, 256), numpy.float32)
    out = numpy.asarray(CF.lake_fade(Image.fromarray(a), colour, w, 4.0,
                                     known=numpy.zeros_like(known)))
    assert (out == a).all()


def test_tiles_meet_at_one_water_colour():
    # a lake across two tiles' border (column 48 of the 3x3 reference), its
    # colour changing across it (a silt plume); each tile knows its own
    # water and BEYOND_M of the next one's
    n = 96
    mpp = 50 * n / (3 * 4096)  # 50 m per reference pixel
    ref = numpy.zeros((n, n, 3), numpy.uint8)
    ref[:] = (55, 140, 145)
    ref[..., 0] = numpy.linspace(130, 40, n).astype(numpy.uint8)
    reach = int(CF.BEYOND_M / 50)
    wa = numpy.zeros((n, n), numpy.float32)
    wa[:, :48 + reach] = 1
    wb = numpy.zeros((n, n), numpy.float32)
    wb[:, 48 - reach:] = 1
    im = Image.fromarray(ref)
    (ca, _) = CF.water_colour(im, wa, mpp, (0, 48, 0, n))
    (cb, _) = CF.water_colour(im, wb, mpp, (48, n, 0, n))
    # the middle third is columns 32..63: the border at its column 16
    assert numpy.abs(ca[:, 15] - cb[:, 16]).max() < 3
    # 850 m off the border about half of its colour (16 levels from the
    # water's own there) is left of the blend over BLEND_M
    (ra, _) = CF.water_colour(im, wa, mpp)
    assert numpy.abs(ca[:, 0] - ra[:, 0]).max() < 9


def _mosaic_textures():
    """A 3 x 4 mosaic of S-px textures cut from one continuous ground whose
    blue cast changes over the border of textures (1, 1) and (2, 1), and
    the reference mosaic (one colour) at 256 px per texture."""
    (h, w) = (3 * S, 4 * S)
    x = numpy.arange(w, dtype=float)[None, :, None]
    ramp = numpy.clip((x - 1.85 * S) / (0.3 * S), 0, 1)  # 1.85 S .. 2.15 S
    base = numpy.array((100, 108, 90), float) + ramp * numpy.array(
        (-14, 4, 30), float)
    rnd = numpy.random.default_rng(5).uniform(-15, 15, (h, w, 1))
    big = numpy.clip(base + rnd, 0, 255).round().astype(numpy.uint8)
    tex = {(i, j): Image.fromarray(big[j * S:(j + 1) * S, i * S:(i + 1) * S])
           for i in range(4) for j in range(3)}
    return tex, ground((95, 105, 80), size=256 * 3, amp=0)


def _corrected(tex, ref3, i, j, with_neighbours):
    nb = {(dx, dy): tex.get((i + dx, j + dy)) for dx in (-1, 0, 1)
          for dy in (-1, 0, 1) if (dx, dy) != (0, 0)}
    if with_neighbours:
        return numpy.asarray(CF.apply(tex[(i, j)], ref3, nb), float)
    middle = ref3.crop((256, 256, 512, 512))
    return numpy.asarray(CF.apply(tex[(i, j)], middle), float)


def test_neighbours_meet_without_a_step():
    (tex, ref3) = _mosaic_textures()
    steps = {}
    for mode in (False, True):
        a = _corrected(tex, ref3, 1, 1, mode)
        b = _corrected(tex, ref3, 2, 1, mode)
        # the last columns of a against the first of b (8 px, 64 rows each)
        ea = a[:, -8:].reshape(8, 64, 8, 3).mean((1, 2))
        eb = b[:, :8].reshape(8, 64, 8, 3).mean((1, 2))
        steps[mode] = numpy.abs(ea - eb).max()
    assert steps[False] > 5        # on its own: the step this fixes
    assert steps[True] < 2.5


def test_missing_neighbour_is_filled_from_around():
    (tex, ref3) = _mosaic_textures()
    nb = {(dx, dy): None for dx in (-1, 0, 1) for dy in (-1, 0, 1)
          if (dx, dy) != (0, 0)}
    out = CF.apply(tex[(1, 1)], ref3, nb)
    alone = CF.apply(tex[(1, 1)], ref3.crop((256, 256, 512, 512)))
    # without neighbours the 3 x 3 way is the texture's own correction
    assert numpy.abs(numpy.asarray(out, float)
                     - numpy.asarray(alone, float)).mean() < 1.0
