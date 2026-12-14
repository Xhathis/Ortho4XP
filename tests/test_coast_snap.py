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


# Water areas (#177): a round lake at 100 m in a steep valley; its OSM
# polygon is 40 m too small (its edge out on the water).
CX, CY = 0.5, 0.5                          # lake centre, tile coordinates
R_LAKE, R_ISLAND = 700.0, 250.0            # metres


def _radial_dem(island=False):
    """Lake level 100 m inside R_LAKE (and, with island, land again inside
    R_ISLAND), steep ground outside."""
    kx = GEO.lon_to_m(LAT + 0.5)
    lat = GT[3] + (numpy.arange(NY) + 0.5) * GT[5]
    lon = GT[0] + (numpy.arange(NX) + 0.5) * GT[1]
    (X, Y) = numpy.meshgrid((lon - LON - CX) * kx, (lat - LAT - CY) * GEO.lat_to_m)
    r = numpy.hypot(X, Y)
    arr = numpy.where(r < R_LAKE, 100.0, numpy.minimum(250.0, 120 + 2 * (r - R_LAKE)))
    if island:
        arr = numpy.where(r < R_ISLAND, numpy.minimum(250.0, 120 + 2 * (R_ISLAND - r)), arr)
    return COAST.grid_sampler(arr, GT, LAT, LON)


def _circle(r_m, n=72, ccw=True):
    kx = GEO.lon_to_m(LAT + 0.5)
    a = numpy.linspace(0, 2 * numpy.pi, n, endpoint=False)
    if not ccw:
        a = -a
    return numpy.stack([CX + r_m * numpy.cos(a) / kx,
                        CY + r_m * numpy.sin(a) / GEO.lat_to_m], 1)


def _radii(ring):
    kx = GEO.lon_to_m(LAT + 0.5)
    c = numpy.asarray(ring.coords)
    return numpy.hypot((c[:, 0] - CX) * kx, (c[:, 1] - CY) * GEO.lat_to_m)


@pytest.mark.parametrize("ccw", [True, False])
def test_lake_too_small_grows_onto_its_shore(ccw):
    # either orientation in: the rings are oriented before the snap
    lake = geometry.Polygon(_circle(R_LAKE - 40, ccw=ccw))
    ([out, none], info) = COAST.snap_water(
        [geometry.MultiPolygon([lake]), geometry.MultiPolygon()], _radial_dem(), LAT)
    assert none.is_empty
    assert out.geom_type == "MultiPolygon" and out.is_valid
    r = _radii(out.geoms[0].exterior)
    assert numpy.median(r) == pytest.approx(R_LAKE, abs=8)
    assert info["placed"] > 0 and info["invalid"] == 0


def test_island_in_a_lake_shrinks_onto_its_shore():
    # the island's OSM ring is 40 m too big (out on the water); the lake's
    # outer ring is right
    lake = geometry.Polygon(_circle(R_LAKE), [_circle(R_ISLAND + 40)])
    ([out], info) = COAST.snap_water([lake], _radial_dem(island=True), LAT)
    assert out.geom_type == "Polygon" and out.is_valid
    assert numpy.median(_radii(out.interiors[0])) == pytest.approx(R_ISLAND, abs=8)
    assert numpy.median(_radii(out.exterior)) == pytest.approx(R_LAKE, abs=8)


def test_apply_water_keeps_the_areas_when_off():
    areas = [geometry.Polygon(_circle(R_LAKE)), geometry.MultiPolygon()]
    tile = types.SimpleNamespace(coast_snap_dem=False, lat=LAT, lon=LON)
    assert COAST.apply_water(areas, tile) is areas


def test_narrow_water_gives_no_evidence():
    # a 120 m wide lake arm at 100 m between steep banks: every profile
    # reaches the far bank within WATER_FROM_M..S_OUT_M, so no move
    lat = GT[3] + (numpy.arange(NY) + 0.5) * GT[5]
    m = numpy.abs((lat - LAT - CY) * GEO.lat_to_m)
    col = numpy.where(m < 60, 100.0, numpy.minimum(250.0, 120 + 2 * (m - 60)))
    sample = COAST.grid_sampler(numpy.repeat(col[:, None], NX, 1), GT, LAT, LON)
    river = geometry.box(0.2, CY - 40 / GEO.lat_to_m, 0.8, CY + 40 / GEO.lat_to_m)
    ([out], info) = COAST.snap_water([river], sample, LAT)
    assert info["placed"] == 0
    assert out.is_valid


def test_island_touching_the_shore_gets_its_shape_back_alone():
    # OSM: an island touching the lake's shore at one point (valid); moved
    # 10 m outward it would cross the shore: only the island goes back
    shell = numpy.array([(0, 0), (10, 0), (10, 10), (0, 10), (0, 0)], float)
    hole = numpy.array([(0, 5), (3, 4), (3, 6), (0, 5)], float)
    p = geometry.Polygon(shell, [hole])
    assert p.is_valid
    moved_shell = shell * 1.01
    moved_hole = hole - [1, 0]                  # now crosses the shell
    out = COAST._valid_polygon(p, [moved_shell, moved_hole])
    assert out is not None and out.is_valid
    assert numpy.allclose(out.exterior.coords, moved_shell)
    assert numpy.allclose(out.interiors[0].coords, hole)


def test_small_ring_stays_a_ring_when_simplified():
    plan = {"xy": numpy.array([(0, 0), (1, 0.5), (2, 0), (1, 0.4)], float),
            "n": numpy.zeros((4, 2)), "d": numpy.zeros(4), "closed": True,
            "k": numpy.array([1.0, 1.0])}
    assert len(COAST._coords(plan)) >= 4


def test_river_stays_as_osm_has_it_and_the_lake_beside_it_moves():
    # the round lake 40 m too small, and a river polygon (fixed) running
    # into it from the east, its mouth overlapping the lake
    kx = GEO.lon_to_m(LAT + 0.5)
    lake = geometry.Polygon(_circle(R_LAKE - 40))
    river = geometry.box(CX + (R_LAKE - 100) / kx, CY - 30 / GEO.lat_to_m,
                         CX + 3000 / kx, CY + 30 / GEO.lat_to_m)
    ([out], info) = COAST.snap_water([geometry.MultiPolygon([lake, river])],
                                     _radial_dem(), LAT, fixed=[river])
    (new_lake, new_river) = out.geoms
    assert new_river.equals(river) and info["fixed"] == 1
    r = _radii(new_lake.exterior)
    assert numpy.median(r) == pytest.approx(R_LAKE, abs=8)


def test_river_tags():
    import O4_Vector_Map as VM
    assert VM.is_river_water({"natural": "water", "water": "river"})
    assert VM.is_river_water({"waterway": "riverbank"})
    assert VM.is_river_water({"waterway": "dock"})
    assert not VM.is_river_water({"natural": "water", "water": "lake"})
    assert not VM.is_river_water({"natural": "water"})


def test_water_cache_keeps_the_water_subtag():
    import O4_Geofabrik as GFB
    assert "water" in GFB.TAGS_OF_INTEREST["water"]


def test_failed_arcticdem_fails_the_snap(monkeypatch, tmp_path):
    """ArcticDEM's download failed (PGC down): a snap tile used to keep
    OSM's coast without a word in the log, and step 2 could still mesh on
    ArcticDEM - #175's dark cliffs. Now step 1 fails and can be run again;
    where ArcticDEM has no data the coast stays as before (overnight
    review, 2026-12-13)."""
    import O4_ArcticDEM as ARCTIC
    import O4_DEM_Utils as DEM
    import O4_File_Names as FNAMES
    monkeypatch.setattr(FNAMES, "Elevation_dir", str(tmp_path))
    monkeypatch.setattr(DEM, "ensure_elevation", lambda *a, **k: None)
    monkeypatch.setattr(COAST, "_SAMPLER", {})
    monkeypatch.setattr(COAST, "has_gdal", True)
    tile = types.SimpleNamespace(lat=64, lon=-52, coast_snap_dem=True)
    coast = geometry.MultiLineString([[(-51.9, 64.1), (-51.8, 64.2)]])
    monkeypatch.setattr(ARCTIC, "ensure", lambda *a, **k: ARCTIC.FAILED)
    with pytest.raises(RuntimeError):
        COAST.apply(coast, tile)
    monkeypatch.setattr(COAST, "_SAMPLER", {})
    monkeypatch.setattr(ARCTIC, "ensure", lambda *a, **k: ARCTIC.NO_COVERAGE)
    assert COAST.apply(coast, tile) is coast
