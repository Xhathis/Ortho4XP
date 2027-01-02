"""Land with a sliver of sea (#307), bright bottoms (#308), green straits
and even water (#309), a capture of its own (#310)."""
import numpy
import pytest
from PIL import Image

import O4_Colour_Field as CF
import O4_Sea_Depth as DEPTH
import O4_XP_Water as XPW

XP = (17, 52, 80)
N = 48


def keep_of(ref, depth_w):
    (keep, _) = DEPTH.reference_weights(
        Image.new("RGB", (3 * N, 3 * N), ref),
        numpy.full((N, N, 3), XP, numpy.float32),
        numpy.full((N, N), depth_w, numpy.float32), 20.0)
    return keep


@pytest.mark.parametrize("ref, depth_w, kept", [
    ((20, 50, 46), 1.0, True),      # the strait at Singapore, 40 m deep
    ((28, 62, 56), 1.0, True),
    ((110, 104, 88), 0.0, True),    # Surabaya's mud bank
    ((110, 104, 88), 1.0, False),   # a brown haze over deep water
    ((10, 18, 31), 1.0, False),     # Palau, deep
    ((9, 18, 23), 1.0, False),      # the Gulf of Bangkok's middle
    ((200, 200, 205), 0.0, False)])  # a cloud of the reference
def test_where_the_reference_keeps_its_colour(ref, depth_w, kept):
    keep = keep_of(ref, depth_w)
    assert (keep.min() > 0.8) if kept else (keep.max() < 0.2)


@pytest.mark.parametrize("photo, ref, kept", [
    ((215, 205, 180), (250, 250, 245), True),
    ((30, 60, 90), (250, 250, 250), False),     # cloud in the reference
    ((240, 240, 240), (20, 40, 60), False),     # cloud in the photo
    ((90, 200, 210), (60, 200, 215), False)])   # turquoise water
def test_white_sand(photo, ref, kept):
    def full(c):
        return numpy.full((N, N, 3), c, numpy.float32)
    w = DEPTH.white_sand(full(photo), full(ref), 20.0)
    assert (w.min() > 0.9) if kept else (w.max() < 0.1)


def test_structure_tells_reef_from_mud():
    rng = numpy.random.default_rng(1)
    a = numpy.full((3 * N, 3 * N, 3), (25, 55, 50), numpy.uint8)
    assert DEPTH.structure(Image.fromarray(a), N, 20.0).max() == 0
    spots = rng.random((3 * N // 6, 3 * N // 6)) < 0.3
    a[numpy.kron(spots, numpy.ones((6, 6))) > 0] = (70, 150, 140)
    assert DEPTH.structure(Image.fromarray(a), N, 20.0).min() > 0.9


def test_even_sand_bank_keeps_the_photo():
    bank = Image.new("RGB", (3 * N, 3 * N), (60, 170, 170))
    assert DEPTH.structure(bank, N, 20.0).min() > 0.9


@pytest.mark.parametrize("box, land", [
    ((-25.48, 37.7186, -25.47, 37.718600001), True),   # a sliver
    ((-26.0, 37.0, -25.0, 38.0), False),               # open sea
    (None, True)])
def test_land_texture(monkeypatch, box, land):
    tris = numpy.zeros((0, 3, 2), numpy.float32)
    if box is not None:
        (w, s, e, n) = box
        tris = numpy.array([[(w, s), (e, s), (e, n)], [(w, s), (e, n), (w, n)]])
    monkeypatch.setitem(CF.all_water, "+37-026", tris)
    assert XPW.land_texture(37, -26, 28128, 25328, 16) is land


def test_a_tile_without_its_mesh_is_as_before():
    assert XPW.land_texture(1, 2, 0, 0, 16) is False


def blocks(tone, ref_l=26.0):
    """3 x 3 textures of ground (Lab) darker by tone[texture] in the
    reference than in the photo."""
    n = CF.BLOCKS
    br = numpy.zeros((3 * n, 3 * n, 3), numpy.float32)
    br[..., 0] = ref_l
    br[..., 2] = 10
    bo = br.copy()
    bo[..., 0] += numpy.kron(numpy.asarray(tone, numpy.float32),
                             numpy.ones((n, n), numpy.float32))
    return bo, br


def middle(a):
    n = CF.BLOCKS
    return a[n:2 * n, n:2 * n, 0]


def test_a_pale_texture_takes_its_whole_tone():
    (bo, br) = blocks([[12] * 3, [12, 32, 12], [12] * 3])
    assert numpy.allclose(middle(CF.correction_blocks(bo, br)), -32, atol=1)


def test_its_neighbour_is_not_darkened():
    (bo, br) = blocks([[12] * 3, [12, 12, 32], [12] * 3])
    c = middle(CF.correction_blocks(bo, br))
    assert abs(c[8, -1] - c[8, 0]) < 1.5


def test_a_texture_paler_than_the_content_limit():
    (bo, br) = blocks([[12] * 3, [12, 42, 12], [12] * 3])
    assert numpy.allclose(middle(CF.correction_blocks(bo, br)), -42, atol=1)


def test_the_same_capture_goes_on_across_the_edge():
    (bo, br) = blocks([[10, 10, 15]] * 3)
    c = middle(CF.correction_blocks(bo, br))
    assert c[8, -1] < c[8, 0] - 1


def test_joined_is_the_same_from_both_sides():
    (bo, br) = blocks([[10, 10, 24]] * 3)
    (d, w) = CF._comparable(bo, br)
    a = CF.joined(d, w)[1, 2]
    n = CF.BLOCKS
    b = CF.joined(numpy.roll(d, -n, 1), numpy.roll(w, -n, 1))[1, 0]
    assert 0 < a < 1 and a == pytest.approx(b)
