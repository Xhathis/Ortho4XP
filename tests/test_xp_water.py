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


# #174: the fade looks across texture borders, and a texture with no mask
# of its own gets one when the photo's water just beyond it would show.

def _mask_tile(tmp_path, monkeypatch, mask_zl=16):
    import O4_File_Names as FNAMES
    monkeypatch.setattr(FNAMES, "Mask_dir", str(tmp_path / "Masks"))
    return types.SimpleNamespace(lat=61, lon=-46, mask_zl=mask_zl,
                                 water_tech="XP12", imprint_masks_to_dds=True)


def _write_block(tile, m_til_x, m_til_y, image):
    import O4_File_Names as FNAMES
    folder = FNAMES.mask_dir(tile.lat, tile.lon)
    os.makedirs(folder, exist_ok=True)
    image.save(os.path.join(folder, FNAMES.legacy_mask(m_til_x, m_til_y)))


def _block_origin():
    (til_x, til_y) = GEO.wgs84_to_gtile(61.5, -45.5, 16)
    return (til_x // 16 * 16, til_y // 16 * 16)


def test_fade_continues_across_a_texture_border(tmp_path, monkeypatch):
    tile = _mask_tile(tmp_path, monkeypatch)
    (x0, y0) = _block_origin()
    # land in the east 3 % of the west block only: the east block has no
    # shore of its own, but its west edge is ~150 m from it
    west = Image.new("L", (4096, 4096), 0)
    west.paste(255, (4096 - 120, 0, 4096, 4096))
    _write_block(tile, x0, y0, west)
    _write_block(tile, x0 + 16, y0, Image.new("L", (4096, 4096), 0))
    w_west = XPW.shore_fade(tile, x0, y0, 16, 512)
    w_east = XPW.shore_fade(tile, x0 + 16, y0, 16, 512)
    assert w_west[:, -2:].max() == 0  # land
    # the east block's west edge is part way into the fade, not open water
    assert 0 < w_east[256, 0] < 0.9
    assert w_east[256, -1] == pytest.approx(1)
    # and the fade is continuous at the shared border
    assert abs(float(w_east[256, 0]) - float(w_east[256, 1])) < 0.1


def test_missing_neighbour_block_follows_the_facing_edge(tmp_path,
                                                         monkeypatch):
    tile = _mask_tile(tmp_path, monkeypatch)
    (x0, y0) = _block_origin()
    # land along the whole east edge: the block east of it (no mask file,
    # no shore near it) is land, not water
    block = Image.new("L", (4096, 4096), 0)
    block.paste(255, (2048, 0, 4096, 4096))
    _write_block(tile, x0, y0, block)
    w = XPW.shore_fade(tile, x0, y0, 16, 512)
    assert w[:, 256:].max() == 0
    assert w[256, 10] == pytest.approx(1)


def test_shore_fade_none_without_masks_or_below_mask_zl(tmp_path,
                                                        monkeypatch):
    tile = _mask_tile(tmp_path, monkeypatch)
    (x0, y0) = _block_origin()
    assert XPW.shore_fade(tile, x0, y0, 16, 512) is None
    assert XPW.shore_fade(types.SimpleNamespace(lat=61, lon=-46), x0, y0,
                          16, 512) is None
    _write_block(tile, x0, y0, Image.new("L", (4096, 4096), 0))
    assert XPW.shore_fade(tile, x0 // 2, y0 // 2, 15, 512) is None


def test_fade_of_a_zl18_texture_is_its_part_of_the_block(tmp_path,
                                                        monkeypatch):
    tile = _mask_tile(tmp_path, monkeypatch)
    (x0, y0) = _block_origin()
    block = Image.new("L", (4096, 4096), 0)
    block.paste(255, (0, 0, 1024, 4096))  # land in the west quarter
    _write_block(tile, x0, y0, block)
    w = XPW.shore_fade(tile, 4 * x0, 4 * y0, 18, 512)  # NW ZL18 texture
    assert w.max() == 0  # all land
    w = XPW.shore_fade(tile, 4 * x0 + 16, 4 * y0, 18, 512)  # its east one
    # ~1.3 km wide: part way ~150 m in, open water at its far edge
    assert w[256, 0] < 0.05 and 0 < w[256, 60] < 1
    assert w[256, -1] == pytest.approx(1)


def test_mask_for_plain_water_next_to_photo_water(tmp_path, monkeypatch):
    tile = _mask_tile(tmp_path, monkeypatch)
    gs = _xplane(tmp_path)
    monkeypatch.setattr(XPW.OVL, "custom_overlay_src", gs)
    monkeypatch.setattr(XPW.OVL, "custom_overlay_src_alternate", "")
    (x0, y0) = _block_origin()
    west = Image.new("L", (4096, 4096), 0)
    west.paste(255, (4096 - 120, 0, 4096, 4096))
    _write_block(tile, x0, y0, west)
    # shore within FADE_M of its border: an all-water mask
    m = XPW.fade_only_mask(tile, x0 + 16, y0, 16, "GO2")
    assert m is not None and m.size == (4096, 4096)
    assert m.getextrema() == (0, 0)
    # two blocks out: open water, plain X-Plane water as before
    assert XPW.fade_only_mask(tile, x0 + 32, y0, 16, "GO2") is None
    # only with XP12 water in the DDS
    tile.imprint_masks_to_dds = False
    assert XPW.fade_only_mask(tile, x0 + 16, y0, 16, "GO2") is None


def test_imprint_mask_uses_the_blocks_fade(tmp_path, monkeypatch):
    tile = _mask_tile(tmp_path, monkeypatch)
    gs = _xplane(tmp_path)
    monkeypatch.setattr(XPW.OVL, "custom_overlay_src", gs)
    monkeypatch.setattr(XPW.OVL, "custom_overlay_src_alternate", "")
    (x0, y0) = _block_origin()
    west = Image.new("L", (4096, 4096), 0)
    west.paste(255, (4096 - 120, 0, 4096, 4096))
    _write_block(tile, x0, y0, west)
    image = Image.new("RGB", (4096, 4096), (220, 230, 240))
    mask = Image.new("L", (4096, 4096), 0)  # the east texture: all water
    out = IMG._imprint_mask(tile, image, mask, x0 + 16, y0, 16, "dds")
    # its west edge keeps part of the photo's colour, as the west
    # texture's east edge does; the far side is X-Plane's
    assert out.getpixel((2, 2000))[0] > 30
    assert out.getpixel((4090, 2000))[:3] == (13, 32, 51)
