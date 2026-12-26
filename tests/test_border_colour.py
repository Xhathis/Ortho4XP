"""Textures over a tile's border come out alike in both tiles: sea_seams
sees the sea on both sides (#286), colour_field the same neighbour photos
whichever tile is built first (#285)."""
import os
import types

import numpy
import pytest
from PIL import Image

import O4_Colour_Field as CF
import O4_File_Names as FNAMES
import O4_Geo_Utils as GEO
import O4_Imagery_Utils as IMG
import O4_Sea_Seams as SEA_SEAMS

ZL = 16
PROV = {"code": "T", "imagery_dir": "normal", "grid_type": "webmercator"}


def border_texture():
    """(x, y) of a texture over the border of +55+012 and +55+013."""
    (x, y) = GEO.wgs84_to_orthogrid(55.5, 12.9999, ZL)
    assert IMG.texture_tiles(x, y, ZL) == [(55, 12), (55, 13)]
    return (x, y)


def tile(lon):
    return types.SimpleNamespace(lat=55, lon=lon, mask_zl=ZL,
                                 custom_build_dir="")


def write_mask(t, x, y, arr):
    d = FNAMES.mask_dir(t.lat, t.lon)
    os.makedirs(d, exist_ok=True)
    path = os.path.join(d, FNAMES.legacy_mask(x, y))
    Image.fromarray(arr).save(path)
    return path


def halves(x):
    """Triangles (lon, lat) covering each tile's half of the texture."""
    out = {}
    for lon in (12, 13):
        (a, b) = (lon, lon + 1)
        out[lon] = numpy.array([[(a, 55), (b, 55), (b, 56)],
                                [(a, 55), (b, 56), (a, 56)]], dtype=float)
    return out


@pytest.fixture
def seen(monkeypatch):
    """The (water, ice) each _sea_seams call gave the seam search."""
    calls = []

    def level(image, water, m_px, ice=True):
        calls.append((numpy.asarray(water).copy(), ice))
        return image
    monkeypatch.setattr(SEA_SEAMS, "level_seams", level)
    monkeypatch.setattr(IMG, "sea_seams", True)
    yield calls
    for d in (CF.all_water, CF.inland_water, CF.max_altitude):
        d.clear()


def test_sea_seams_sees_the_same_sea_in_both_tiles(seen):
    (x, y) = border_texture()
    # land in the texture's east only, a blurred shore beside it
    arr = numpy.zeros((4096, 4096), numpy.uint8)
    arr[:, 3000:] = 255
    arr[:, 2800:3000] = 200
    tris = halves(x)
    paths = []
    for lon in (12, 13):
        t = tile(lon)
        paths.append(write_mask(t, x, y, arr))
        key = FNAMES.short_latlon(55, lon)
        # the west tile's mesh is all sea, the east one knows a lake too
        CF.all_water[key] = tris[lon]
        CF.inland_water[key] = numpy.empty((0, 3, 2))
        CF.max_altitude[key] = 10.0 if lon == 12 else 4000.0
        IMG._sea_seams(t, Image.new("RGB", (256, 256)), x, y, ZL)
    for p in paths:
        os.remove(p)
    ((a, ice_a), (b, ice_b)) = seen
    assert numpy.array_equal(a, b) and ice_a == ice_b
    n = a.shape[0]
    assert a[:, :int(n * 0.72)].min() == 1  # the shore's blur is sea
    assert a[:, int(n * 0.74):].max() == 0


def test_without_a_mask_the_sea_goes_on_beyond_the_border(seen):
    (x, y) = border_texture()
    CF.all_water["+55+012"] = halves(x)[12]
    IMG._sea_seams(tile(12), Image.new("RGB", (256, 256)), x, y, ZL)
    assert seen[0][0].min() == 1


def test_a_texture_inside_the_tile_keeps_its_own_triangles(seen):
    (x, y) = GEO.wgs84_to_orthogrid(55.5, 12.5, ZL)
    path = write_mask(tile(12), x, y, numpy.full((4096, 4096), 255,
                                                 numpy.uint8))
    CF.all_water["+55+012"] = halves(x)[12]
    IMG._sea_seams(tile(12), Image.new("RGB", (256, 256)), x, y, ZL)
    os.remove(path)
    assert seen[0][0].min() == 1


@pytest.fixture
def near(monkeypatch):
    """Provider T; downloads give a grey JPG each and are listed."""
    monkeypatch.setattr(IMG, "providers_dict", {"T": PROV})
    monkeypatch.delenv("O4_REBUILD_SINCE", raising=False)
    got = []

    def download(file_dir, file_name, x, y, zl, code, tile_coords=None):
        got.append((x, y, zl, code))
        os.makedirs(file_dir, exist_ok=True)
        Image.new("RGB", (64, 64), (x % 200, y % 200, 7)).save(
            os.path.join(file_dir, file_name))
        IMG.downloaded_imgs.setdefault(tile_coords, set()).add(file_name)
        return 1
    monkeypatch.setattr(IMG, "download_jpeg_ortho", download)
    import shutil
    for lon in (12, 13):
        shutil.rmtree(os.path.join(FNAMES.Imagery_dir,
                                   FNAMES.short_latlon(55, lon)),
                      ignore_errors=True)
        os.makedirs(FNAMES.build_dir(55, lon, ""), exist_ok=True)
    yield got
    for lon in (12, 13):
        shutil.rmtree(FNAMES.build_dir(55, lon, ""), ignore_errors=True)
        shutil.rmtree(os.path.join(FNAMES.Imagery_dir,
                                   FNAMES.short_latlon(55, lon)),
                      ignore_errors=True)


def put(lon, x, y, colour=(1, 2, 3)):
    d = FNAMES.jpeg_file_dir_from_attributes(55, lon, ZL, PROV)
    os.makedirs(d, exist_ok=True)
    path = os.path.join(d, FNAMES.jpeg_file_name_from_attributes(
        x, y, ZL, "T"))
    Image.new("RGB", (64, 64), colour).save(path)
    return path


def test_the_tile_built_first_fetches_what_lies_beyond(near):
    (x, y) = border_texture()
    for dy in (-16, 0, 16):
        for dx in (-16, 0):
            put(12, x + dx, y + dy)
    assert IMG.fetch_near_textures(tile(12), [(x, y, ZL, "T")], 2) == 3
    assert sorted(near) == [(x + 16, y + d, ZL, "T") for d in (-16, 0, 16)]
    images = IMG._neighbour_images(tile(12), x, y, ZL, "T")
    assert all(v is not None for v in images.values())
    # kept apart from the next tile's own textures and from the records
    assert not os.path.isfile(os.path.join(
        FNAMES.jpeg_file_dir_from_attributes(55, 13, ZL, PROV),
        FNAMES.jpeg_file_name_from_attributes(x + 16, y, ZL, "T")))
    assert not [k for k in IMG.downloaded_imgs if str(k).endswith("near")]
    # once: a rerun finds them
    assert IMG.fetch_near_textures(tile(12), [(x, y, ZL, "T")], 2) == 0
    assert len(near) == 3


def test_nothing_for_textures_inside_or_beside_no_tile(near):
    import shutil
    (x, y) = border_texture()
    assert IMG.near_textures_missing(
        tile(12), [(x - 64, y, ZL, "T")]) == []
    shutil.rmtree(FNAMES.build_dir(55, 13, ""))
    missing = IMG.near_textures_missing(tile(12), [(x, y, ZL, "T")])
    assert missing and all(
        (55, 12) in IMG.texture_tiles(a, b, z) for (a, b, z, _) in missing)


def test_a_photo_the_rebuild_makes_again_is_not_used(near, monkeypatch):
    (x, y) = border_texture()
    path = put(13, x + 16, y)
    args = (tile(12), x + 16, y, ZL, PROV)
    assert IMG._neighbour_path(*args) == path
    monkeypatch.setenv("O4_REBUILD_SINCE", "2026-01-01T00:00")
    os.utime(path, (1.7e9, 1.7e9))  # 2023
    assert IMG._neighbour_path(*args) is None
    os.utime(path)
    assert IMG._neighbour_path(*args) == path


def test_other_rules_other_copy(near, monkeypatch):
    (x, y) = border_texture()
    before = IMG._near_path(tile(12), x, y, ZL, PROV)
    monkeypatch.setattr(IMG, "IMAGERY_RULES", IMG.IMAGERY_RULES + 1)
    assert IMG._near_path(tile(12), x, y, ZL, PROV) != before


def test_a_failed_or_white_one_is_left_out(near, monkeypatch):
    (x, y) = border_texture()

    def white(file_dir, file_name, *a, tile_coords=None):
        os.makedirs(file_dir, exist_ok=True)
        Image.new("RGB", (64, 64), "white").save(
            os.path.join(file_dir, file_name))
        IMG.incomplete_imgs.setdefault(tile_coords, []).append(file_name)
        return 1
    monkeypatch.setattr(IMG, "download_jpeg_ortho", white)
    assert IMG.fetch_near_textures(tile(12), [(x, y, ZL, "T")]) == 0
    assert not [k for k in IMG.incomplete_imgs if str(k).endswith("near")]
    assert IMG._neighbour_images(tile(12), x, y, ZL, "T")[(1, 0)] is None
    d = FNAMES.jpeg_file_dir_from_attributes(55, 12, ZL, PROV)
    assert not os.path.isdir(d) or os.listdir(d) == []
