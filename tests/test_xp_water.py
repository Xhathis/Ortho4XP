"""#173: masked sea textures fade the photo's colour under the water into
X-Plane 12's own water colour away from the shore."""
import os
import types

import numpy
import pytest
from PIL import Image

import O4_Geo_Utils as GEO
import O4_Imagery_Utils as IMG
import O4_XP_Water as XPW


def _xplane(tmp_path, tile_map=None, any_colour=(13, 32, 51)):
    """A fake X-Plane folder with water maps; returns the Global Scenery
    folder the overlay settings would name."""
    water = tmp_path / "X-Plane 12" / "Resources" / "bitmaps" / "world" / "water"
    water.mkdir(parents=True)
    Image.new("RGBA", (64, 64), any_colour + (191,)).save(water / "any.png")
    if tile_map is not None:
        (folder, name, image) = tile_map
        (water / folder).mkdir()
        image.save(water / folder / name)
    gs = tmp_path / "X-Plane 12" / "Global Scenery" / "X-Plane 12 Global Scenery"
    gs.mkdir(parents=True)
    return str(gs)


@pytest.fixture(autouse=True)
def _fresh_cache():
    XPW._maps.clear()
    XPW._noted.clear()
    yield
    XPW._maps.clear()


def test_root_and_map_path(tmp_path):
    split = Image.new("RGB", (512, 512), (1, 2, 3))
    gs = _xplane(tmp_path, ("+60-050", "+61-046.png", split))
    root = XPW.xplane_root(["", gs])
    assert root == str(tmp_path / "X-Plane 12")
    assert XPW.map_path(root, 61, -46).endswith(
        os.path.join("+60-050", "+61-046.png"))
    # no map for the tile: X-Plane's any.png
    assert XPW.map_path(root, 61, -45).endswith("any.png")
    # negative latitudes floor to the 10 x 10 block below
    assert XPW.map_path(root, -9, 114).endswith("any.png")
    assert XPW.xplane_root([str(tmp_path / "nowhere")]) is None


def test_map_colours_north_up():
    wmap = numpy.zeros((512, 512, 3), numpy.float32)
    wmap[:256] = (200, 0, 0)  # north half
    wmap[256:] = (0, 0, 200)
    c = XPW.map_colours(wmap, 61, -46, numpy.array([61.9, 61.1]),
                        numpy.array([-45.5]))
    assert tuple(c[0, 0]) == (200, 0, 0)
    assert tuple(c[1, 0]) == (0, 0, 200)


def test_fade_weights_zero_on_shore_one_far_out():
    mask = numpy.zeros((512, 512), numpy.uint8)
    mask[:, :100] = 255
    # the faint tail of the mask blur does not count as shore
    mask[:, 100:200] = 20
    w = XPW.fade_weights(mask, 2.0, 512)  # 2 m per px
    assert w[:, :95].max() == 0
    # 150 m from the shore: part way
    assert 0 < w[256, 175] < 1
    # more than FADE_M out: all X-Plane's colour
    assert w[:, 100 + int(XPW.FADE_M / 2) + 5:].min() == pytest.approx(1)
    assert numpy.all(numpy.diff(w[256, 100:]) >= -1e-6)
    assert not XPW.fade_weights(numpy.full((8, 8), 255, numpy.uint8),
                                2.0, 8).any()
    assert XPW.fade_weights(numpy.zeros((8, 8), numpy.uint8),
                            2.0, 8).min() == 1


def test_blend_keeps_land_and_shore_takes_xplane_colour_offshore(tmp_path):
    gs = _xplane(tmp_path)  # any.png only: (13, 32, 51)
    (til_x, til_y) = GEO.wgs84_to_gtile(61.5, -45.5, 16)
    (til_x, til_y) = (til_x // 16 * 16, til_y // 16 * 16)
    image = Image.new("RGB", (4096, 4096), (220, 230, 240))
    mask = Image.new("L", (4096, 4096), 0)
    mask.paste(255, (0, 0, 400, 4096))  # land along the west edge
    out = XPW.blend_water_colour(image, mask, 61, -46, til_x, til_y, 16,
                                 srcs=[gs])
    a = numpy.asarray(out)
    assert tuple(a[2000, 100]) == (220, 230, 240)  # land
    assert tuple(a[2000, 4000]) == (13, 32, 51)  # open water
    mid = a[2000, 400 + 80]  # ~90 m out: still mostly the photo
    assert mid[0] > 150


def test_no_xplane_maps_leaves_image_alone(tmp_path):
    image = Image.new("RGB", (64, 64), (220, 230, 240))
    mask = Image.new("L", (64, 64), 0)
    out = XPW.blend_water_colour(image, mask, 61, -46, 0, 0, 16,
                                 srcs=[str(tmp_path / "none")])
    assert out is image


@pytest.mark.parametrize("water_tech, kind, changed", [
    ("XP12", "dds", True),
    ("XP11 + bathy", "dds", False),
    ("XP12", "tif", False),
])
def test_imprint_mask_blends_only_xp12_dds(tmp_path, monkeypatch,
                                           water_tech, kind, changed):
    gs = _xplane(tmp_path)
    monkeypatch.setattr(XPW.OVL, "custom_overlay_src", gs)
    monkeypatch.setattr(XPW.OVL, "custom_overlay_src_alternate", "")
    tile = types.SimpleNamespace(water_tech=water_tech, lat=61, lon=-46)
    (til_x, til_y) = GEO.wgs84_to_gtile(61.5, -45.5, 16)
    image = Image.new("RGB", (4096, 4096), (220, 230, 240))
    mask = Image.new("L", (4096, 4096), 0)
    out = IMG._imprint_mask(tile, image, mask, til_x // 16 * 16,
                            til_y // 16 * 16, 16, kind)
    assert out.mode == "RGBA"
    px = out.getpixel((2000, 2000))
    assert px[3] == 0
    assert (px[:3] == (13, 32, 51)) == changed
