"""Capture seams on inland water (#183): GO2's straight-edged blocks of
another water colour are found and levelled out; the photo's own detail,
its shores and its natural plumes stay."""
import math

import numpy
from PIL import Image

import O4_Colour_Field as CF
import O4_Imagery_Utils as IMG
import O4_Lake_Seams as SEAMS

S = 1024  # texture size in these tests
M_PX = 2.0  # metres per pixel: the texture is 2 km wide


def lake(seed=1, amp=6):
    """(rgb float array, water bool): a lake over the whole texture but a
    strip of land in the west (x < 80), with fine detail (waves)."""
    rnd = numpy.random.default_rng(seed).normal(0, amp, (S, S, 1))
    a = numpy.array((70.0, 110.0, 115.0)) + rnd
    water = numpy.ones((S, S), dtype=bool)
    water[:, :80] = False
    a[~water] = (60, 80, 40)
    return (a, water)


def block(a, x_top=600, x_bottom=592, y_end=640, step=-30.0, ramp=10):
    """a with a capture block east of a nearly vertical edge (from x_top at
    the top to x_bottom at y_end) down to y_end, step darker, blended over
    ramp pixels like GO2's."""
    (y, x) = numpy.mgrid[0:S, 0:S].astype(float)
    edge = x_top + (x_bottom - x_top) * y / y_end
    tx = numpy.clip((x - edge) / ramp + 0.5, 0, 1)
    ty = numpy.clip((y_end - y) / ramp + 0.5, 0, 1)
    a = a.copy()
    a[80 <= x] += (step * tx * ty)[80 <= x][:, None]
    return a


def image(a):
    return Image.fromarray(numpy.clip(a, 0, 255).round().astype(numpy.uint8))


def mean(img, box):
    (x0, y0, x1, y1) = box
    return numpy.asarray(img, dtype=float)[y0:y1, x0:x1].mean((0, 1))


def test_block_levelled_detail_kept():
    (a, water) = lake()
    a = block(a)
    src = image(a)
    out = SEAMS.level_seams(src, water, M_PX)
    assert out is not src
    # inside the block and west of it, either side of its west edge, and
    # inside it and south of it, either side of its south edge
    west = mean(out, (480, 200, 540, 400))
    inside = mean(out, (640, 200, 700, 400))
    south = mean(out, (700, 700, 760, 760))
    below = mean(out, (700, 560, 760, 620))
    assert numpy.abs(inside - west).max() < 4
    assert numpy.abs(below - south).max() < 4
    # the step was 30
    assert numpy.abs(mean(src, (640, 200, 700, 400))
                     - mean(src, (480, 200, 540, 400))).max() > 25
    # the waves are kept: the fine detail's spread inside the block
    o = numpy.asarray(out, dtype=float)[200:400, 640:700, 1]
    s = numpy.asarray(src, dtype=float)[200:400, 640:700, 1]
    assert abs(o.std() - s.std()) < 1.5
    assert numpy.corrcoef(o.ravel(), s.ravel())[0, 1] > 0.9
    # the land is not touched
    assert (numpy.asarray(out)[:, :80] == numpy.asarray(src)[:, :80]).all()


def test_no_step_left_on_the_seam_itself():
    (a, water) = lake(amp=2)
    out = numpy.asarray(SEAMS.level_seams(image(block(a)), water, M_PX),
                        dtype=float).mean(-1)
    # across the edge at y 300 (x ~ 596): the profile, averaged over 40
    # rows, has no dip or step of more than a few levels
    prof = out[280:320, 520:660].mean(0)
    assert prof.max() - prof.min() < 6


def test_plain_lake_untouched():
    (a, water) = lake()
    src = image(a)
    assert SEAMS.level_seams(src, water, M_PX) is src


def test_curved_plume_is_no_seam():
    (a, water) = lake()
    (y, x) = numpy.mgrid[0:S, 0:S].astype(float)
    # a sediment plume 25 levels lighter with a sharp but curved edge
    plume = numpy.hypot(x - 300, y - 300) < 250
    a[plume & water] += 25
    src = image(a)
    assert SEAMS.level_seams(src, water, M_PX) is src


def test_straight_shore_is_no_seam():
    (a, water) = lake()
    # the land strip's straight edge at x 80 is 50 levels off the water
    assert SEAMS.find_seams(a.mean(-1).astype(numpy.float32), water,
                            M_PX) == []


def test_short_edge_is_no_seam():
    (a, water) = lake()
    # straight but only 100 m long
    a = block(a, x_top=600, x_bottom=600, y_end=50)
    src = image(a)
    assert SEAMS.level_seams(src, water, M_PX) is src


def test_label_pieces():
    m = numpy.zeros((6, 7), dtype=bool)
    m[0, :] = True       # a U: joined through its top row
    m[:, 0] = True
    m[:, 6] = True
    m[3:5, 2:5] = True   # an island piece
    (labels, count) = SEAMS._label(m)
    assert count == 2
    assert labels[5, 0] == labels[5, 6] == labels[0, 3] != labels[3, 3]
    assert (labels > 0).tolist() == m.tolist()


def test_piece_into_the_next_tile_fades_at_the_border():
    (a, water) = lake(amp=2)
    a = block(a)
    # the tile ends at x 1000: the block goes on into the next tile
    out = SEAMS.level_seams(image(a), water, M_PX, inside=(0, 1000, 0, S))
    src = image(a)
    d = numpy.asarray(out, dtype=float) - numpy.asarray(src, dtype=float)
    # at the border nothing is changed, the copy of the next tile meets it
    assert numpy.abs(d[100:500, 999]).max() < 2
    # 700 m from the border (fade 1 km) the block is lifted: of its step
    # (30) it takes ~21 (the rest of the lake, as large, the other 9),
    # faded to ~0.7
    assert d[200:400, 640:660].mean() > 10


def test_hook_off_or_without_triangles(monkeypatch):
    img = image(lake()[0])

    class Tile:
        lat = 66
        lon = 14
    monkeypatch.setattr(IMG, "lake_seams", False)
    assert IMG._lake_seams(Tile, img, 35312, 16432, 16) is img
    monkeypatch.setattr(IMG, "lake_seams", True)
    monkeypatch.setattr(CF, "inland_water", {})
    assert IMG._lake_seams(Tile, img, 35312, 16432, 16) is img


def test_hook_levels_a_block_on_the_tiles_water(monkeypatch):
    (a, _) = lake()
    a[:, :80] = (70, 110, 115)  # all water here
    img = image(block(a))
    (x0, y0, z) = (35312, 16432, 16)
    n = 2.0 ** z

    def lonlat(px, py):
        lon = px / n * 360 - 180
        lat = math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * py / n))))
        return (lon, lat)
    # one water quad over the whole texture (two triangles)
    c = [lonlat(x0 + i, y0 + j) for (i, j) in ((0, 0), (16, 0), (16, 16),
                                                (0, 16))]
    tris = numpy.array([[c[0], c[1], c[2]], [c[0], c[2], c[3]]])
    monkeypatch.setattr(CF, "inland_water", {"+66+014": tris})
    monkeypatch.setattr(IMG, "lake_seams", True)

    class Tile:
        lat = 66
        lon = 14
    out = IMG._lake_seams(Tile, img, x0, y0, z)
    assert out is not img
    assert out.size == img.size
    west = mean(out, (480, 200, 540, 400))
    inside = mean(out, (640, 200, 700, 400))
    assert numpy.abs(inside - west).max() < 5


def test_slanted_edge_is_no_seam():
    # a mountain's shadow across the lake: straight, sharp, 30 darker,
    # but at 30 degrees to the texture's axes
    (a, water) = lake()
    (y, x) = numpy.mgrid[0:S, 0:S].astype(float)
    a[(y > 300 + (x - 80) * math.tan(math.radians(30))) & water] -= 30
    src = image(a)
    assert SEAMS.level_seams(src, water, M_PX) is src


def test_frozen_lake_edge_is_no_seam():
    # ice on the eastern part of the lake, its edge straight and vertical
    (a, water) = lake()
    a[:, 600:] = (205, 215, 220)
    src = image(a)
    assert SEAMS.level_seams(src, water, M_PX) is src
