"""A lake across a tile border is faded the same way in both tiles (#284):
step 1 keeps the water beyond the border, step 3 uses its real shape."""
import math
import types

import numpy
import pytest
from PIL import Image
from shapely import geometry

import O4_Colour_Field as CF
import O4_File_Names as FNAMES
import O4_Imagery_Utils as IMG
import O4_Tile_Utils as TILE
import O4_Vector_Utils as VECT

ZL = 16
LAT0 = 66.4


def texture_over(lon, lat=LAT0):
    n = 2 ** ZL
    x = int((lon / 360 + 0.5) * n) // 16 * 16
    r = math.radians(lat)
    y = int((1 - math.log(math.tan(r) + 1 / math.cos(r)) / math.pi)
            / 2 * n) // 16 * 16
    return (x, y)


def lake(west, east):
    """A lake of +66+013/+66+014 wide west of 14 E and a narrow arm east
    of it, with an island (lon, lat)."""
    return geometry.Polygon(
        [(14 - west, 66.36), (14, 66.36), (14, 66.398), (14 + east, 66.398),
         (14 + east, 66.402), (14, 66.402), (14, 66.44), (14 - west, 66.44)],
        [[(13.97, 66.41), (13.975, 66.41), (13.975, 66.414), (13.97, 66.414)]])


def tris_of(polygon, lon0):
    """Triangles of the polygon's part in tile lon0, its island left out."""
    from shapely import constrained_delaunay_triangles
    part = polygon.intersection(geometry.box(lon0, 66, lon0 + 1, 67))
    return numpy.array([list(t.exterior.coords)[:3] for t in
                        constrained_delaunay_triangles(part).geoms])


def relative(polygon, lon0):
    return geometry.Polygon(
        [(x - lon0, y - 66) for (x, y) in polygon.exterior.coords],
        [[(x - lon0, y - 66) for (x, y) in r.coords]
         for r in polygon.interiors])


@pytest.fixture
def two_tiles(monkeypatch):
    monkeypatch.setattr(CF, "inland_water", {})
    monkeypatch.setattr(CF, "border_water", {})
    pol = lake(0.05, 0.05)
    for lon0 in (13, 14):
        CF.inland_water[f"+66+0{lon0}"] = tris_of(pol, lon0)
        CF.set_border_water(66, lon0, VECT.border_water([relative(pol, lon0)]))
    return pol


def test_only_water_over_the_border_is_kept_with_its_islands():
    inside = geometry.box(0.4, 0.4, 0.5, 0.5)
    over = geometry.box(-0.1, 0.4, 0.1, 0.5).difference(
        geometry.box(-0.06, 0.44, -0.04, 0.46))
    [part] = VECT.border_water([inside, over])
    assert part.bounds == pytest.approx((-0.1, 0.4, 0.1, 0.5))
    assert len(part.interiors) == 1
    # tiny pieces that step 1 does not build, and what no texture reaches
    assert VECT.border_water([over], area_limit=1) == []
    [part] = VECT.border_water([geometry.box(-1, 0.4, 0.1, 0.5)])
    assert part.bounds[0] == pytest.approx(-VECT.BORDER_WATER_REACH)


def test_file_roundtrip_and_not_known(tmp_path):
    path = str(tmp_path / "x.border_water")
    assert VECT.read_border_water(path) is None
    VECT.write_border_water(path, [])
    assert VECT.read_border_water(path) == []
    pol = geometry.box(-0.1, 0.4, 0, 0.5)
    VECT.write_border_water(path, [pol])
    assert VECT.read_border_water(path)[0].equals(pol)
    with open(path, "w", encoding="utf-8") as f:
        f.write("[")
    assert VECT.read_border_water(path) is None


def test_removed_with_the_mesh(tmp_path):
    path = FNAMES.border_water_file(str(tmp_path), 66, 14)
    VECT.write_border_water(path, [])
    TILE._remove_mesh_files(str(tmp_path), 66, 14)
    assert VECT.read_border_water(path) is None


def test_both_tiles_see_the_same_lake(two_tiles):
    (x, y) = texture_over(14.0)
    (w, e) = [CF.lake_mask("over", CF.inland_water[k], CF.border_water[k],
                           66, lo, x, y, ZL, 512, 16)
              for (k, lo) in (("+66+013", 13), ("+66+014", 14))]
    assert w.any() and (w != e).mean() < 1e-3
    # nothing of it is left for the tile's own lakes
    assert CF.lake_mask("own", CF.inland_water["+66+013"],
                        CF.border_water["+66+013"], 66, 13, x, y, ZL, 512,
                        16) is None


def test_islands_are_land_and_lakes_on_them_water():
    (x, y) = texture_over(14.0)
    (n, lon0) = (2 ** ZL, (x / 2 ** ZL - 0.5) * 360)
    big = geometry.box(lon0 - 14 - 0.01, 0.3, lon0 - 14 + 0.09, 0.5)
    hole = geometry.box(lon0 - 14 + 0.02, 0.3, lon0 - 14 + 0.06, 0.49)
    pond = geometry.box(lon0 - 14 + 0.035, 0.31, lon0 - 14 + 0.045, 0.48)
    CF.set_border_water(66, 14, [pond, big.difference(hole)])
    m = CF.polygon_raster(CF.border_water.pop("+66+014"), x, y, ZL, 256)
    row = m[128]
    px = [int(d / 360 * n / 16 * 256) for d in (0.01, 0.028, 0.04, 0.052, 0.07)]
    assert row[px].tolist() == [1, 0, 1, 0, 1]


def test_a_lake_wide_on_one_side_fades_alike(two_tiles, monkeypatch):
    # the arm's 440 m at the border were copied over the whole west side, so
    # the east tile's copy kept the photo where the west one had faded it
    ref = Image.new("RGB", (192, 192), (60, 95, 90))
    monkeypatch.setattr(IMG, "colour_reference3", lambda *a: ref)
    monkeypatch.setattr(IMG, "lake_fade", True)
    (x, y) = texture_over(14.0)
    photo = Image.new("RGB", (1024, 1024), (90, 120, 110))
    out = [numpy.asarray(IMG._lake_fade(
        types.SimpleNamespace(lat=66, lon=lo), photo, x, y, ZL)).astype(int)
        for lo in (13, 14)]
    assert out[0][..., 0].min() < 63                    # faded somewhere
    assert numpy.abs(out[0] - out[1]).max() <= 6


def test_another_lake_does_not_tint_a_border_lake(two_tiles, monkeypatch):
    # a dark lake of the east tile beside the arm: the west tile does not
    # know it, so it must not count in the border lake's colour
    (x, y) = texture_over(14.0)
    dark = geometry.box(14.004, 66.404, 14.04, 66.43)
    CF.inland_water["+66+014"] = numpy.concatenate(
        [CF.inland_water["+66+014"], tris_of(dark, 14)])
    ref = numpy.zeros((192, 192, 3), numpy.uint8)
    ref[:] = (60, 130, 125)
    n = 2 ** ZL
    r = [math.radians(a) for a in (66.43, 66.404)]
    (j0, j1) = [int(((1 - math.log(math.tan(a) + 1 / math.cos(a)) / math.pi)
                     / 2 * n - y + 16) * 4) for a in r]
    (i0, i1) = [int(((a / 360 + 0.5) * n - x + 16) * 4)
                for a in (14.004, 14.04)]
    ref[j0:j1, i0:i1] = (15, 20, 25)
    monkeypatch.setattr(IMG, "colour_reference3",
                        lambda *a: Image.fromarray(ref))
    monkeypatch.setattr(IMG, "lake_fade", True)
    photo = Image.new("RGB", (1024, 1024), (70, 120, 110))
    (w, e) = [numpy.asarray(IMG._lake_fade(
        types.SimpleNamespace(lat=66, lon=lo), photo, x, y, ZL)).astype(int)
        for lo in (13, 14)]
    c = int(((14 / 360 + 0.5) * n - x) * 64)
    assert numpy.abs(w[:, c - 4:c + 4] - e[:, c - 4:c + 4]).max() <= 2


def test_no_line_where_the_border_colour_ends():
    # not known beyond (an older step 1): the colour of the border's water
    # is blended in over BLEND_M, without a cut where its band is left
    n = 288
    mpp = 25 * n / (3 * 4096)  # 25 m per reference pixel
    ref = numpy.zeros((n, n, 3), numpy.uint8)
    ref[:] = (120, 130, 130)
    ref[:, :100] = (60, 80, 90)
    water = numpy.ones((n, n), numpy.float32)
    (c, _) = CF.water_colour(Image.fromarray(ref), water, mpp, (100, n, 0, n))
    step = numpy.abs(numpy.diff(c, axis=1)).max()
    assert step < 6
