"""Lakes crossing a tile border (#233): sampled whole, over both tiles'
elevation, they get the same level in each tile."""
import os
import types

import numpy
import pytest
from shapely import geometry

import O4_DEM_Utils as DEM
import O4_File_Names as FNAMES
import O4_Vector_Map as VMAP
import O4_Vector_Utils as VECT


class FakeDem:
    x0 = y0 = 0.0
    x1 = y1 = 1.0
    nxdem = nydem = 3601

    def __init__(self, f, dx=0.0):
        (self.f, self.dx) = (f, dx)

    def alt_vec(self, points):
        p = numpy.asarray(points, dtype=float)
        return self.f(p[:, 0] + self.dx, p[:, 1])


def area(own, neighbours):
    alt = DEM.AreaAltitudes(own, 66, 14, lambda lat, lon: None)
    alt.dems.update(neighbours)
    return alt


def reservoir(x):
    """The lake at 547 m west of the border (x < 1 in the west tile's
    frame), its bare low-water bottom east of it rising from 552 m."""
    return numpy.where(x < 1, 547.0, 552.0 + 2000 * (x - 1))


def lake_levels_both_ways(f, f_east=None, lake=(0.7, 1.05)):
    """lake_levels of one lake in the west and the east tile; f (and
    f_east, the east tile's survey) of the west tile's x."""
    f_east = f_east or f
    (x0, x1) = lake
    west_lake = geometry.box(x0, 0.4, x1, 0.42)      # west tile's frame
    west_dem = FakeDem(lambda x, y: f(x))
    east_dem = FakeDem(lambda x, y: f_east(x), dx=1.0)
    west = VECT.lake_levels([west_lake], west_dem, 0,
                            area(west_dem, {(1, 0): east_dem}))
    east_lake = geometry.box(x0 - 1, 0.4, x1 - 1, 0.42)
    east = VECT.lake_levels([east_lake], east_dem, 0,
                            area(east_dem, {(-1, 0): west_dem}))
    return (west, east)


def test_a_lake_across_the_border_gets_one_level_in_both_tiles():
    (west, east) = lake_levels_both_ways(reservoir)
    assert [round(level, 6) for (level, _) in west] == [547.0]
    assert [round(level, 6) for (level, _) in east] == [547.0]
    # each tile gets its own part only, its border included
    (minx, _, maxx, _) = west[0][1].bounds
    assert minx < 0.71 and 1.0 < maxx <= 1 + VECT.LAKE_TILE_MARGIN + 1e-9
    (minx, _, maxx, _) = east[0][1].bounds
    assert -VECT.LAKE_TILE_MARGIN - 1e-9 <= minx < 0 and maxx > 0.04


def test_without_the_neighbour_the_east_part_was_left_unlevelled():
    east_dem = FakeDem(lambda x, y: reservoir(x), dx=1.0)
    east_part = geometry.box(0, 0.4, 0.05, 0.42)
    assert VECT.lake_levels([east_part], east_dem, 0) == []


def test_two_surveys_one_lake_level_at_the_median():
    # the same lake 1.4 m apart in the two tiles' elevation (each tile's
    # survey covers its own tile and its edge): one level in both
    (west, east) = lake_levels_both_ways(
        lambda x: numpy.full(len(x), 627.6), lambda x: numpy.full(len(x), 629.0))
    assert len(west) == len(east) == 1
    assert west[0][0] == east[0][0] == 627.6
    # half and half: no survey holds 60% of the samples, but each part is
    # flat on its own: one level between them
    (west, east) = lake_levels_both_ways(
        lambda x: numpy.full(len(x), 627.6),
        lambda x: numpy.full(len(x), 629.0), lake=(0.95, 1.05))
    assert len(west) == len(east) == 1
    assert west[0][0] == east[0][0] and 627.6 <= west[0][0] <= 629.0


def test_flat_across_tiles():
    i = numpy.array([0] * 20 + [1] * 30)
    j = numpy.zeros(50, dtype=int)
    z = numpy.r_[numpy.full(20, 10.0), numpy.full(30, 11.5)]
    assert VECT.flat_across_tiles(z, (i, j)) == (True, 11.5)
    z_far = numpy.r_[numpy.full(20, 10.0), numpy.full(30, 13.0)]
    assert not VECT.flat_across_tiles(z_far, (i, j))[0]
    z_river = numpy.r_[numpy.full(20, 10.0), numpy.linspace(10, 12, 30)]
    assert not VECT.flat_across_tiles(z_river, (i, j))[0]
    # one tile alone is not "across tiles"
    assert not VECT.flat_across_tiles(z[:20], (i[:20], j[:20]))[0]


def test_area_altitudes_reads_each_tile_in_its_frame():
    own = FakeDem(lambda x, y: 100 + 0 * x)
    east = FakeDem(lambda x, y: 200 + 10 * x)
    alt = area(own, {(1, 0): east})
    z = alt(numpy.array([[0.5, 0.5], [1.0, 0.5], [1.5, 0.5], [2.5, 0.5],
                         [0.5, 1.5]]))
    # its own edge is its own; beyond the 3x3 tiles and unreadable: NaN
    assert z[0] == 100 and z[1] == 100 and z[2] == 205
    assert numpy.isnan(z[3]) and numpy.isnan(z[4])
    assert alt.dems[(0, 1)] is None


def test_neighbour_dem_setting(tmp_path):
    tile = types.SimpleNamespace(
        custom_dem=DEM.available_sources[13], fill_nodata=True,
        custom_build_dir="")
    # no tile config: this tile's
    assert VMAP.neighbour_dem_setting(tile, 66, 15) == (
        DEM.available_sources[13], True)
    folder = FNAMES.build_dir(66, 15, "")
    os.makedirs(folder, exist_ok=True)
    with open(os.path.join(folder, "Ortho4XP_+66+015.cfg"), "w") as f:
        f.write("custom_dem=\nfill_nodata=False\n")
    assert VMAP.neighbour_dem_setting(tile, 66, 15) == ("", "to zero")
    # a file of this tile's own is no source for another tile
    tile.custom_dem = str(tmp_path / "my_tile.tif")
    assert VMAP.neighbour_dem_setting(tile, 67, 15) is None
    tile.custom_dem = str(tmp_path / "{latlon}.tif")
    assert VMAP.neighbour_dem_setting(tile, 67, 15)[0] == tile.custom_dem


def test_combined_raster_without_margin_reads_the_tile_alone(monkeypatch):
    lat, lon = 46, 7
    tiles = numpy.ones((180, 360), dtype=numpy.uint8)   # land everywhere
    monkeypatch.setattr(DEM.Image, "open", lambda path: tiles)
    path = FNAMES.elevation_data("View", lat, lon)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    grid = numpy.arange(3601 * 3601, dtype=">i2").reshape(3601, 3601) % 997
    grid.astype(">i2").tofile(path)
    asked = []

    def ensure(source, la, lo, verbose=True):
        asked.append((la, lo))
        return (la, lo) == (lat, lon)

    monkeypatch.setattr(DEM, "ensure_elevation", ensure)
    (epsg, x0, y0, x1, y1, nodata, nx, ny, alt) = DEM.build_combined_raster(
        "View", lat, lon, False, margin=False)
    assert asked == [(lat, lon)]
    assert (x0, y0, x1, y1, nx, ny) == (0, 0, 1, 1, 3601, 3601)
    assert numpy.array_equal(alt, grid.astype(numpy.float32))


class CoarseDem(FakeDem):
    nxdem = nydem = 1201  # 3", beside a 1" tile


def test_tiles_of_two_grids_give_one_level():
    # #264: a Best (1") tile beside a Viewfinder (3") one sampled a lake
    # each on its own grid; split near half and half, the median of all
    # fell on the west survey's side in one tile and the east's in the
    # other (11 of 400 random placements before, 0 now)
    rng = numpy.random.default_rng(0)
    differ = 0
    for _ in range(150):
        (w0, frac) = (rng.uniform(0.01, 0.05), rng.uniform(0.35, 0.65))
        (x0, x1) = (1 - w0, 1 - w0 + w0 / frac)
        (y0, h) = (rng.uniform(0.2, 0.7), rng.uniform(0.005, 0.03))
        # the edge line is shared (#239): 629.0 on x = 1 in both
        west_dem = FakeDem(lambda x, y: numpy.where(x > 1 - 1e-9, 629.0,
                                                    627.6))
        east_dem = CoarseDem(lambda x, y: numpy.full(len(x), 629.0), dx=1.0)
        west = VECT.lake_levels([geometry.box(x0, y0, x1, y0 + h)],
                                west_dem, 0,
                                area(west_dem, {(1, 0): east_dem}))
        east = VECT.lake_levels([geometry.box(x0 - 1, y0, x1 - 1, y0 + h)],
                                east_dem, 0,
                                area(east_dem, {(-1, 0): west_dem}))
        assert len(west) == len(east) == 1
        differ += abs(west[0][0] - east[0][0]) > 0.01
    assert differ == 0


def test_dems_over_skips_a_corner_the_lake_does_not_touch():
    """An L-shaped lake east and north of the tile reaches the north-east
    corner tile's bounding box only: that elevation is not loaded (R6)."""
    loaded = []

    class Area(DEM.AreaAltitudes):
        def dem(self, i, j):
            loaded.append((i, j))
            return FakeDem(lambda x, y: x * 0)

    alt = Area(FakeDem(lambda x, y: x * 0), 66, 14, lambda lat, lon: None)
    lake = geometry.Polygon([(0.5, 0.5), (1.5, 0.5), (1.5, 0.9), (0.9, 0.9),
                             (0.9, 1.5), (0.5, 1.5)])
    assert len(alt.dems_over(lake)) == 3
    assert sorted(loaded) == [(0, 0), (0, 1), (1, 0)]


def blended_and_raw_levels(monkeypatch, lake, raw):
    """lake_levels from the west and the east tile when each tile's own
    elevation is bent at the shared border (#239) and the files are raw."""
    def bend(x, y):
        return raw(x) + 30 * numpy.clip(1 - numpy.abs(x - 1) / 0.01, 0, 1)

    def read(lat, lon, source="", fill_nodata=True, margin=True, **_):
        assert margin is False  # the same read in both tiles
        return FakeDem(lambda x, y: raw(x), dx=lon - 14.0)

    monkeypatch.setattr(DEM, "DEM", read)
    out = []
    for lon in (14, 15):
        own = FakeDem(bend, dx=lon - 14.0)
        alt = DEM.AreaAltitudes(own, 66, lon, lambda lat, lon: ("", True),
                                own_source=("", True))
        (x0, x1) = (v - (lon - 14) for v in lake)
        out.append(VECT.lake_levels([geometry.box(x0, 0.4, x1, 0.42)], own,
                                    0, alt))
    return out


def test_blended_edges_do_not_split_a_border_lake(monkeypatch):
    """#281: mostly in one tile, the lake was flat for the tile that read
    that part raw and rough for the tile that had it blended."""
    (west, east) = blended_and_raw_levels(
        monkeypatch, (0.992, 1.002), lambda x: numpy.full(len(x), 450.0))
    assert [round(level, 6) for (level, _) in west] == [450.0]
    assert [round(level, 6) for (level, _) in east] == [450.0]


def test_a_lake_in_the_blend_zone_keeps_its_flat_level(monkeypatch):
    (west, east) = blended_and_raw_levels(
        monkeypatch, (0.992, 0.998), lambda x: numpy.full(len(x), 450.0))
    assert [round(level, 6) for (level, _) in west] == [450.0]


def test_a_lake_well_inside_takes_the_tiles_own_elevation(monkeypatch):
    """Airport ramps and smoothing are in it, and no file is read again."""
    monkeypatch.setattr(DEM, "DEM", None)
    own = FakeDem(lambda x, y: numpy.full(len(x), 12.0))
    alt = DEM.AreaAltitudes(own, 66, 14, lambda lat, lon: None,
                            own_source=("", True))
    lakes = VECT.lake_levels([geometry.box(0.5, 0.4, 0.52, 0.42)], own, 0, alt)
    assert [level for (level, _) in lakes] == [12.0]


def test_own_elevation_that_cannot_be_read_again_fails(monkeypatch):
    def broken(*_, **__):
        raise OSError("gone")

    monkeypatch.setattr(DEM, "DEM", broken)
    alt = DEM.AreaAltitudes(None, 66, 14, lambda lat, lon: None,
                            own_source=("", True))
    with pytest.raises(DEM.DEMError):
        alt(numpy.array([[0.5, 0.5]]))
