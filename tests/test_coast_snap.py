"""#175: OSM's coastline snapped to ArcticDEM's shore (coast_snap_dem).

A synthetic DEM in EPSG:4326 over part of tile +61-046: the true shore is
the parallel 61.5 N, the sea north of it at 0 m. OSM's line is put 40 m
out on the water (as at Thule, Ilulissat, Narsarsuaq), with the sea on
its right as OSM draws it.
"""
import types

import numpy
import pytest
from shapely import geometry

import O4_Cfg_Vars as CFGV
import O4_Coast_Snap as COAST
import O4_Geo_Utils as GEO

LAT, LON = 61, -46
Y_SHORE = 0.5                      # tile coordinates (degrees from SW)
DY = 40 / GEO.lat_to_m             # 40 m in latitude
# DEM window: lat 61.46-61.54, lon -45.95..-45.05
GT = (-45.95, 0.0002, 0, 61.54, 0, -0.0001)
NY, NX = 800, 4500


def _dem(land, sea_noise=0.0):
    """Heights on the window: land(m south of the shore) south of the
    shore, 0 m (with noise) north of it."""
    lat = GT[3] + (numpy.arange(NY) + 0.5) * GT[5]
    south_m = (LAT + Y_SHORE - lat) * GEO.lat_to_m
    col = numpy.where(south_m > 0, land(numpy.maximum(south_m, 0)), 0.0)
    arr = numpy.repeat(col[:, None], NX, axis=1)
    if sea_noise:
        rng = numpy.random.default_rng(0)
        arr[south_m <= 0] += rng.normal(0, sea_noise, ((south_m <= 0).sum(), NX))
    return COAST.grid_sampler(arr, GT, LAT, LON)


def cliff(m):
    return numpy.minimum(150.0, 20 + 2 * m)


def beach(m):
    return 0.02 * m


def _osm_line(y, x0=0.9, x1=0.1, n=5):
    # east to west: the sea (north) on the right
    return numpy.stack([numpy.linspace(x0, x1, n), numpy.full(n, y)], 1)


def test_setting_is_off_by_default():
    v = CFGV.cfg_vars["coast_snap_dem"]
    assert v["type"] is bool and v["default"] is False
    assert "coast_snap_dem" in CFGV.list_vector_vars


def test_apply_keeps_the_coastline_when_off():
    line = geometry.MultiLineString([_osm_line(Y_SHORE + DY)])
    tile = types.SimpleNamespace(coast_snap_dem=False, lat=LAT, lon=LON)
    assert COAST.apply(line, tile) is line


def test_cliff_line_out_on_the_water_moves_onto_the_shore():
    (new, found, d) = COAST.snap_line(_osm_line(Y_SHORE + DY), _dem(cliff), LAT)
    assert found > 0
    mid = new[(new[:, 0] > 0.3) & (new[:, 0] < 0.7)]
    err_m = (mid[:, 1] - Y_SHORE) * GEO.lat_to_m
    # bilinear sampling of a grid this coarse (11 m, ArcticDEM's file is
    # 15 m) puts the 2 m line up to half a pixel out
    assert numpy.abs(err_m).max() < 8
    # moved toward land (south): negative moves
    assert numpy.median(d[numpy.abs(d) > 1]) == pytest.approx(-40, abs=8)


def test_beach_is_left_alone():
    # a 2 % beach: the 2 m line climbs 100 m inland, not the waterline
    (new, found, d) = COAST.snap_line(_osm_line(Y_SHORE + DY), _dem(beach), LAT)
    assert found == 0 and numpy.abs(d).max() == 0


def test_rough_water_is_no_evidence():
    # ice or a far shore in the water: no flat water level
    (new, found, d) = COAST.snap_line(
        _osm_line(Y_SHORE + DY), _dem(cliff, sea_noise=6.0), LAT)
    # almost every profile is undecided (the few left are calm by chance
    # and find the real cliff)
    assert found < 0.05 * len(d)


def test_moves_toward_the_sea_are_limited():
    # OSM 60 m inland of the shore: at most MAX_OUT_M out
    (new, found, d) = COAST.snap_line(_osm_line(Y_SHORE - 1.5 * DY), _dem(cliff), LAT)
    assert d.max() <= COAST.MAX_OUT_M + 1e-9


def test_no_move_at_the_tile_edge():
    # the line ends on the tile's west edge (x = 0), where the neighbour
    # tile meets it
    line = _osm_line(Y_SHORE + DY, x0=0.1, x1=0.0, n=3)
    (new, found, d) = COAST.snap_line(line, _dem(cliff), LAT)
    assert new[-1] == pytest.approx(line[-1], abs=1e-12)


def test_line_without_evidence_stays_exactly():
    line = geometry.LineString(_osm_line(Y_SHORE + DY))
    nothing = COAST.grid_sampler(numpy.full((2, 2), numpy.nan), GT, LAT, LON)
    (out, info) = COAST.snap_coastline(geometry.MultiLineString([line]), nothing, LAT)
    # smoothed and simplified again: the same straight line, no new points
    assert out.geoms[0].equals(line)
    assert len(out.geoms[0].coords) <= len(line.coords)
    assert info["placed"] == 0


def test_staircase_is_smoothed_into_its_diagonal():
    # OSM's raster staircase: 75 m steps along a straight shore at 45
    # degrees; no DEM evidence. Smoothed, it lies within a few metres of
    # the diagonal the steps stand for (the corners were 27 m off it).
    kx = GEO.lon_to_m(LAT + 0.5)
    step = 75.0
    pts = [(0.3 * kx, 0.3 * GEO.lat_to_m)]
    for _ in range(40):
        (x, y) = pts[-1]
        pts += [(x + step, y), (x + step, y + step)]
    pts = numpy.array(pts) / [kx, GEO.lat_to_m]
    nothing = COAST.grid_sampler(numpy.full((2, 2), numpy.nan), GT, LAT, LON)
    (out, info) = COAST.snap_coastline(geometry.MultiLineString([pts]), nothing, LAT)
    new = numpy.asarray(out.geoms[0].coords) * [kx, GEO.lat_to_m]
    x0 = 0.3 * kx - 0.3 * GEO.lat_to_m
    off = numpy.abs((new[:, 0] - new[:, 1]) - x0 - step / 2) / numpy.sqrt(2)
    middle = slice(len(new) // 5, -len(new) // 5)
    assert off[middle].max() < 7


def test_island_ring_shrinks_onto_its_shore_and_stays_closed():
    # a round island 1.5 km across, cliff shore; OSM's ring 40 m too big.
    # OSM draws coastlines with the land on the left: an island's ring
    # runs counter-clockwise.
    kx = GEO.lon_to_m(LAT + 0.5)
    (cx, cy, r) = (0.5, Y_SHORE, 750.0)
    yy = GT[3] + (numpy.arange(NY) + 0.5) * GT[5] - LAT
    xx = GT[0] + (numpy.arange(NX) + 0.5) * GT[1] - LON
    dist = numpy.hypot((xx[None, :] - cx) * kx, (yy[:, None] - cy) * GEO.lat_to_m)
    arr = numpy.where(dist < r, numpy.minimum(150, 20 + 2 * (r - dist)), 0.0)
    sample = COAST.grid_sampler(arr, GT, LAT, LON)
    a = numpy.linspace(0, 2 * numpy.pi, 61)
    ring = numpy.stack([cx + (r + 40) * numpy.cos(a) / kx,
                        cy + (r + 40) * numpy.sin(a) / GEO.lat_to_m], 1)
    ring[-1] = ring[0]
    (out, info) = COAST.snap_coastline(
        geometry.MultiLineString([ring]), sample, LAT)
    new = numpy.asarray(out.geoms[0].coords)
    assert numpy.allclose(new[0], new[-1])
    rad = numpy.hypot((new[:, 0] - cx) * kx, (new[:, 1] - cy) * GEO.lat_to_m)
    assert numpy.median(rad) == pytest.approx(r + 4, abs=6)
    assert out.geoms[0].is_simple


def test_crossings_between_lines_but_not_at_shared_ends():
    a = numpy.array([(0, 0), (1, 0), (2, 0)], float)
    b = numpy.array([(1.5, -1), (1.5, 1)], float)        # crosses a
    c = numpy.array([(2, 0), (3, 1)], float)             # meets a's end
    bad = COAST._crossings([a, b, c])
    assert set(bad) == {0, 1}
    assert bad[0] == {1, 2} and bad[1] == {0, 1}


def test_crossing_of_a_line_with_itself():
    loop = numpy.array([(0, 0), (2, 0), (2, 1), (1, -1)], float)
    assert COAST._crossings([loop]) == {0: {0, 1, 2, 3}}


def test_zigzag_line_moved_without_loops():
    # OSM's line 40 m out on the water, zigzagging 30 m: moving its points
    # toward land along their normals makes loops at the inner corners;
    # the moves fade there and the line stays simple, moved elsewhere
    x = numpy.linspace(0.9, 0.1, 400)
    zig = (numpy.arange(400) % 2) * 30 / GEO.lat_to_m
    line = numpy.stack([x, Y_SHORE + DY + zig], 1)
    (out, info) = COAST.snap_coastline(
        geometry.MultiLineString([line]), _dem(cliff), LAT)
    assert out.geoms[0].is_simple
    assert info["reverted"] == 0 and info["moved_5m"] > 0


def test_osm_crossing_of_its_own_is_left_as_it_is():
    # OSM's line crosses itself already: not a reason to undo the moves
    x = numpy.linspace(0.9, 0.1, 50)
    line = numpy.stack([x, numpy.full(50, Y_SHORE + DY)], 1)
    kink = numpy.array([[0.12, Y_SHORE + DY + 0.001], [0.13, Y_SHORE + DY - 0.001]])
    line = numpy.concatenate([line, kink])
    (out, info) = COAST.snap_coastline(
        geometry.MultiLineString([line]), _dem(cliff), LAT)
    assert info["reverted"] == 0 and info["moved_5m"] > 0
