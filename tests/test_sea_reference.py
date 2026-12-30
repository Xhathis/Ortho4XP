"""sea_depth_fade with colour_field: the cloudless reference decides where
the sea is shallow, not each photo (#293)."""
import types

import numpy
import pytest
from PIL import Image

import O4_Imagery_Utils as IMG
import O4_Sea_Depth as DEPTH
import O4_XP_Water as XPW

XP = (20, 45, 75)
BANK = (60, 170, 170)
BLUE = (25, 60, 110)
GREEN = (15, 130, 115)
(X, Y, ZL) = (18880, 28064, 16)  # Eleuthera


@pytest.fixture
def sea(monkeypatch):
    monkeypatch.setattr(DEPTH, "sea_depth_fade", True)
    monkeypatch.setattr(IMG, "colour_field", True)
    monkeypatch.setattr(XPW, "water_map",
                        lambda lat, lon, srcs=None: numpy.ones((1, 1, 3)))
    monkeypatch.setattr(XPW, "map_colours",
                        lambda wmap, la, lo, lat, lon: numpy.full(
                            (len(lat), len(lon), 3), XP, numpy.float32))

    def depth(value):
        monkeypatch.setattr(DEPTH, "depth_weights", lambda la, lo, lat, lon:
                            numpy.full((len(lat), len(lon)), value,
                                       numpy.float32))
        monkeypatch.setattr(DEPTH, "depths", lambda la, lo, lat, lon:
                            numpy.full((len(lat), len(lon)), 100.0))
    depth(1.0)
    return depth


def _blend(photo, ref3):
    image = photo if isinstance(photo, Image.Image) else Image.new(
        "RGB", (256, 256), photo)
    return numpy.asarray(XPW.blend_water_colour(
        image, Image.new("L", (64, 64), 0), 24, -77, X, Y, ZL, ref3=ref3),
        float)


def _ref(colour):
    return Image.new("RGB", (768, 768), colour)


def _near(a, colour):
    return numpy.abs(a - numpy.array(colour)).max() < 6


def test_photos_of_one_bank_get_one_colour(sea):
    """The green photo among blue ones at Eleuthera: whatever the photo,
    deep by the reference is X-Plane's colour, shallow the reference's."""
    for photo in (GREEN, BLUE, (235, 235, 235)):
        assert _near(_blend(photo, _ref((20, 50, 90))), XP)
        assert _near(_blend(photo, _ref(BANK)), BANK)
    # ETOPO's 0 m changes nothing where the reference shows blue water
    sea(0.0)
    assert _near(_blend(GREEN, _ref(BLUE)), XP)


def test_photo_keeps_its_detail_where_it_agrees(sea):
    rng = numpy.random.default_rng(1)
    a = numpy.array(BANK) + rng.integers(-20, 21, (256, 256, 1))
    photo = Image.fromarray(a.clip(0, 255).astype(numpy.uint8))
    out = _blend(photo, _ref(BANK))
    assert numpy.abs(out - numpy.asarray(photo, float)).mean() < 2


def test_dark_lagoon_is_xplanes_colour(sea):
    """ETOPO calls the lagoon of Male's atoll shallow; the reference is
    nearly black there and the sea went black."""
    sea(0.0)
    assert _near(_blend((5, 20, 18), _ref((4, 18, 16))), XP)
    # seagrass a little darker than X-Plane's water keeps its colour
    assert _near(_blend((9, 47, 45), _ref((9, 47, 45))), (9, 47, 45))


def test_a_bank_goes_on_across_the_texture_border(sea):
    """The reference's bank reaches 2 cells over the border: the weights at
    the edge see the neighbour's reference."""
    a = numpy.zeros((768, 768, 3), numpy.uint8) + numpy.uint8(XP)
    a[:, 500:] = BANK
    left = DEPTH.reference_weights(Image.fromarray(a), numpy.full(
        (256, 256, 3), XP, numpy.float32), None, 10.0)[0]
    b = numpy.roll(a, -256, axis=1)
    b[:, 512:] = BANK
    right = DEPTH.reference_weights(Image.fromarray(b), numpy.full(
        (256, 256, 3), XP, numpy.float32), None, 10.0)[0]
    assert abs(float(left[128, -1]) - float(right[128, 0])) < 0.05


def test_who_decides(sea, monkeypatch):
    assert XPW.reference_decides(X, Y, ZL)
    assert not XPW.reference_decides(35216, 16384, 16)  # 66 N
    monkeypatch.setattr(IMG, "colour_field", False)
    assert not XPW.reference_decides(X, Y, ZL)


def test_offshore_mask_by_the_reference(sea, monkeypatch):
    """No shore near: the reference, not the provider's preview, says if the
    texture is needed; a missing one is imagery that did not come."""
    tile = types.SimpleNamespace(water_tech="XP12", imprint_masks_to_dds=True,
                                 lat=24, lon=-77, mask_zl=16)
    monkeypatch.setattr(XPW, "shore_fade", lambda *a, **k: None)
    monkeypatch.setattr(XPW, "_preview_shallow", lambda *a: pytest.fail("asked"))
    for (colour, want) in ((BANK, True), ((20, 50, 90), False)):
        monkeypatch.setattr(IMG, "colour_reference3", lambda *a: _ref(colour))
        got = XPW.fade_only_mask(tile, X, Y, ZL, "GO2") is not None
        assert got == want

    def missing(*a):
        raise IMG.ReferenceMissing("no EOX")
    monkeypatch.setattr(IMG, "colour_reference3", missing)
    with pytest.raises(XPW.PreviewError):
        XPW.fade_only_mask(tile, X, Y, ZL, "GO2")
