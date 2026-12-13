"""Capture seams on the sea (#192): a block of another capture (the Abaco
L: a pale haze, uneven, its outline open or off any grid) takes the colour
of the sea around it; the photo's own detail and natural gradients stay."""
import math

import numpy
from PIL import Image

import O4_Colour_Field as CF
import O4_Imagery_Utils as IMG
import O4_Sea_Seams as SS

S = 1024  # texture size in these tests
M_PX = 2.0  # metres per pixel: the texture is 2 km wide


def sea(seed=1, amp=6):
    """(rgb float array, water bool): a green bank over the whole texture
    but a strip of land in the west (x < 80), with fine detail (waves)."""
    rnd = numpy.random.default_rng(seed).normal(0, amp, (S, S, 1))
    a = numpy.array((60.0, 120.0, 100.0)) + rnd
    water = numpy.ones((S, S), dtype=bool)
    water[:, :80] = False
    a[~water] = (60, 80, 40)
    return (a, water)


def haze(a, box=(403, 301, 611, 707), left=40.0, right=70.0, ramp=6):
    """a with a hazy block over box (x0, y0, x1, y1: off any grid) lifted
    by left on its west edge to right on its east one (an uneven haze),
    its contrast halved, blended over ramp pixels like GO2's."""
    (x0, y0, x1, y1) = box
    (y, x) = numpy.mgrid[0:S, 0:S].astype(float)
    t = (numpy.clip((x - x0) / ramp + 0.5, 0, 1)
         * numpy.clip((x1 - x) / ramp + 0.5, 0, 1)
         * numpy.clip((y - y0) / ramp + 0.5, 0, 1)
         * numpy.clip((y1 - y) / ramp + 0.5, 0, 1))[..., None]
    lift = (left + (right - left) * numpy.clip((x - x0) / (x1 - x0), 0, 1)
            )[..., None]
    m = a.mean((0, 1))
    hazy = m + (a - m) * 0.5 + lift
    return a * (1 - t) + hazy * t


def image(a):
    return Image.fromarray(numpy.clip(a, 0, 255).round().astype(numpy.uint8))


def mean(img, box):
    (x0, y0, x1, y1) = box
    return numpy.asarray(img, dtype=float)[y0:y1, x0:x1].mean((0, 1))


def test_hazy_block_takes_the_sea_colour():
    (a, water) = sea()
    src = image(haze(a))
    out = SS.level_seams(src, water, M_PX, ice=False)
    assert out is not src
    # either side of the west edge (lifted 40) and of the east one (70)
    (w_out, w_in) = (mean(out, (340, 400, 390, 600)),
                     mean(out, (420, 400, 470, 600)))
    (e_in, e_out) = (mean(out, (545, 400, 595, 600)),
                     mean(out, (625, 400, 675, 600)))
    assert numpy.abs(w_in - w_out).max() < 6
    assert numpy.abs(e_in - e_out).max() < 6
    # the sea around it keeps its colour
    far = mean(out, (800, 100, 950, 250))
    assert numpy.abs(far - (60, 120, 100)).max() < 3


def test_open_outline_still_levelled():
    # the block runs off the texture's south edge: three sides only
    (a, water) = sea()
    src = image(haze(a, box=(403, 301, 611, S + 20), left=50, right=50))
    out = SS.level_seams(src, water, M_PX, ice=False)
    inside = mean(out, (450, 600, 560, 900))
    west = mean(out, (300, 600, 380, 900))
    assert numpy.abs(inside - west).max() < 8


def test_natural_gradient_is_no_seam():
    # a bank darkening towards the deep, no edge in it
    (a, water) = sea()
    (_, x) = numpy.mgrid[0:S, 0:S].astype(float)
    a[water] -= (40 * x / S)[water][:, None]
    src = image(a)
    assert SS.level_seams(src, water, M_PX, ice=False) is src


def test_detail_kept():
    (a, water) = sea(amp=10)
    src = image(haze(a, left=50, right=50))
    out = SS.level_seams(src, water, M_PX, ice=False)
    d = (numpy.asarray(out, dtype=float) - numpy.asarray(src, dtype=float))
    # the correction inside the block is smooth: no new detail, none lost
    inner = d[400:600, 450:560].mean(-1)
    assert inner.std() < 2.5


def test_pale_grey_block_is_ice_where_snow_is_possible():
    (a, water) = sea()
    a[300:700, 400:610] = (175, 180, 182)  # grey, pale: slush on the sea
    src = image(a)
    assert SS.level_seams(src, water, M_PX, ice=True) is src


def _lonlat(px, py, n):
    lon = px / n * 360 - 180
    lat = math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * py / n))))
    return (lon, lat)


def _quad(x0, y0, z):
    n = 2.0 ** z
    c = [_lonlat(x0 + i, y0 + j, n) for (i, j) in ((0, 0), (16, 0), (16, 16),
                                                    (0, 16))]
    return numpy.array([[c[0], c[1], c[2]], [c[0], c[2], c[3]]])


class Tile:
    lat = 26
    lon = -78


def test_hook_off_or_without_triangles(monkeypatch):
    img = image(haze(sea()[0]))
    monkeypatch.setattr(IMG, "sea_seams", False)
    assert IMG._sea_seams(Tile, img, 18720, 27744, 16) is img
    monkeypatch.setattr(IMG, "sea_seams", True)
    monkeypatch.setattr(CF, "all_water", {})
    monkeypatch.setattr(CF, "inland_water", {})
    assert IMG._sea_seams(Tile, img, 18720, 27744, 16) is img


def test_hook_levels_the_sea_not_the_lakes(monkeypatch):
    (a, _) = sea()
    a[:, :80] = (60, 120, 100)  # all water here
    # 2048 px: a ZL16 texture at 26 N is 4.3 m per pixel at this size, the
    # size a 4096 px texture is searched at
    img = image(haze(a)).resize((2 * S, 2 * S), Image.Resampling.BILINEAR)
    (x0, y0, z) = (18720, 27744, 16)
    tris = _quad(x0, y0, z)
    monkeypatch.setattr(IMG, "sea_seams", True)
    monkeypatch.setattr(CF, "max_altitude", {"+26-078": 20.0})
    monkeypatch.setattr(CF, "all_water", {"+26-078": tris})
    monkeypatch.setattr(CF, "inland_water", {})
    out = IMG._sea_seams(Tile, img, x0, y0, z)
    assert out is not img and out.size == img.size
    assert numpy.abs(mean(out, (840, 800, 940, 1200))
                     - mean(out, (680, 800, 780, 1200))).max() < 6
    # the same water as a lake: lake_seams' (#183), left alone here
    monkeypatch.setattr(CF, "inland_water", {"+26-078": tris})
    assert IMG._sea_seams(Tile, img, x0, y0, z) is img


def test_capture_seams_keep_one_sign_and_cross_coasts():
    # three measured seams across x = 500 in a sea with land west of x 80:
    # a capture's (+20 all along), a reef edge's (+20 and -20 by turns)
    # and one along the coast at x = 100 (land within 60 m)
    water = numpy.ones((S, S), dtype=bool)
    water[:, :80] = False
    y = numpy.arange(100, 900, 8, dtype=float)
    one = numpy.full((len(y), 3), 20.0)
    turns = one * numpy.where(numpy.arange(len(y)) % 4 < 2, 1, -1)[:, None]
    seams = [(500, 100, 500, 900, 20), (520, 100, 520, 900, 20),
             (100, 100, 100, 900, 20)]
    jumps = [(numpy.full_like(y, 500), y, 1.0, 0.0, one),
             (numpy.full_like(y, 520), y, 1.0, 0.0, turns),
             (numpy.full_like(y, 100), y, 1.0, 0.0, one)]
    assert SS.capture_seams(seams, jumps, water, M_PX) == [seams[0]]


def test_cloud_edge_is_no_seam():
    # a cloud bank with a straight edge (a capture's border) over the sea:
    # its water is left as it is, nothing is shifted beside it
    (a, water) = sea()
    a[:300, 200:900] = (235, 238, 240)
    src = image(a)
    out = SS.level_seams(src, water, M_PX, ice=False)
    d = numpy.abs(numpy.asarray(out, dtype=float)
                  - numpy.asarray(src, dtype=float))
    assert d[400:, :].max() < 3


def test_one_seam_per_edge():
    # an edge found three times: as itself, as a copy tilted across its
    # blend and as a shorter copy beside it; and a seam of its own 200 px
    # off, and one stepping the other way just beside it (a thin strip)
    edge = (500, 100, 500, 900, 20)
    tilted = (506, 150, 498, 400, 18)
    beside = (495, 600, 495, 800, 15)
    other = (700, 100, 700, 900, 20)
    strip = (504, 300, 504, 500, -20)
    seams = [beside, tilted, other, edge, strip]
    assert sorted(SS.one_per_edge(seams, M_PX)) == sorted([edge, other, strip])


def test_copy_draws_the_strongest_seam_on():
    # an edge's middle found as a short seam with its whole step, and as a
    # longer copy 10 px inside the blend with part of it (the Abaco L's
    # foot): one seam stays, on the strong one's line, over both lengths
    strong = (500, 400, 500, 600, 70)
    copy = (510, 300, 510, 800, 30)
    out = SS.one_per_edge([copy, strong], M_PX)
    assert len(out) == 1
    (x0, y0, x1, y1, step) = out[0]
    assert (round(x0), round(x1), step) == (500, 500, 70)
    assert (round(min(y0, y1)), round(max(y0, y1))) == (300, 800)


def test_copy_walked_the_other_way_is_a_copy():
    # the same edge found once walked down and once up: the step's sign
    # turns with the direction, the edge is still one
    down = (500, 100, 500, 900, 40)
    up = (508, 700, 508, 300, -15)
    assert SS.one_per_edge([up, down], M_PX) == [down]


def test_solve_inverts_the_grid_operator():
    rhs = numpy.random.default_rng(3).normal(0, 1, (37, 41, 3))
    x = SS._solve(rhs)
    assert numpy.abs(SS._apply(x) - rhs).max() < 1e-6
