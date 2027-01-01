"""Muddy shallows by the reference's hue (#305) and ice on lakes (#306)."""
import numpy
import pytest
from PIL import Image

import O4_Colour_Field as CF
import O4_Sea_Depth as DEPTH

XP = (17, 52, 80)


@pytest.mark.parametrize("ref, depth_w, kept", [
    ((11, 33, 21), 0.0, True),     # the Gulf of Bangkok's mud
    ((14, 29, 21), 0.0, True),
    ((11, 33, 21), 1.0, False),    # deep by ETOPO
    ((11, 16, 25), 0.0, False),    # Male's lagoon
    ((7, 18, 20), 0.0, False),     # off Dubai
    ((8, 11, 26), 0.0, False)])    # open ocean
def test_mud_keeps_the_reference_colour(ref, depth_w, kept):
    n = 32
    (keep, colour) = DEPTH.reference_weights(
        Image.new("RGB", (3 * n, 3 * n), ref),
        numpy.full((n, n, 3), XP, numpy.float32),
        numpy.full((n, n), depth_w, numpy.float32), 40.0)
    assert keep.shape == (n, n)
    assert (keep.min() > 0.8) if kept else (keep.max() < 0.2)
    assert numpy.allclose(colour, ref, atol=1)


WATER = (12, 14, 18)
FOREST = (40, 60, 35)
ICE = (200, 190, 185)


def faded(lake, ref_lake=WATER, size=256, radius=40, **kw):
    """The middle and the shore of a lake (radius px of 5 m) of colour lake
    in the photo, ref_lake in the reference."""
    (y, x) = numpy.ogrid[:size, :size]
    inside = (y - size / 2) ** 2 + (x - size / 2) ** 2 < radius ** 2
    im = numpy.where(inside[..., None], lake, FOREST).astype(numpy.uint8)
    ref = numpy.where(inside[..., None], ref_lake, FOREST).astype(numpy.uint8)
    colour = numpy.full((16, 16, 3), WATER, numpy.float32)
    if "ref" not in kw:
        kw["ref"] = Image.fromarray(ref)
    out = CF.lake_fade(Image.fromarray(im), colour,
                       inside.astype(numpy.float32), 5.0,
                       known=numpy.full((16, 16), 0.1, numpy.float32), **kw)
    a = numpy.asarray(out).astype(int)
    c = size // 2
    return a[c, c], a[c, c + radius - 3], a[5, 5]


def test_ice_on_open_water_goes_up_to_the_shore():
    (middle, shore, land) = faded(ICE)
    assert numpy.abs(middle - WATER).max() <= 2
    assert numpy.abs(shore - WATER).max() <= 12
    assert tuple(land) == FOREST


@pytest.mark.parametrize("kw", [
    {"ref": None},
    {"lake": (200, 175, 120)},              # sand
    {"ref_lake": (150, 145, 140)}])         # pale in the reference too
def test_else_the_light_photo_stays(kw):
    lake = kw.pop("lake", ICE)
    (middle, _, _) = faded(lake, **kw)
    assert numpy.abs(middle - lake).max() <= 2
