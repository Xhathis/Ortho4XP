"""Snap the OSM coastline and water shores to ArcticDEM's shore (#175,
opt-in: coast_snap_dem; lakes and rivers since #177).

OSM's coastline in much of Greenland lies 12-44 m south of the real shore,
and its shape is a coarse tracing: measured against ArcticDEM on steep
shores, 14-40 % of the coast of +61-046, +66-054, +69-052 and +76-069 lies
more than 30 m out on the water (GO2's photo agrees with ArcticDEM). The
land triangles there show the photo's sea, with no X-Plane water on it:
dark patches with no waves.

OSM's line is first smoothed along its length (PRE_SIGMA_M): in Greenland
it is often a staircase traced from a raster, whose 50-100 m steps cut
through water and land ("sawtooth and rectangular" dark patches). Then
every point of the (merged) coastline gets a profile across the shore in
the tile's ArcticDEM file (#172, heights above the geoid), from 250 m
inland to 200 m out (s > 0: toward the sea, OSM's right-hand side). The
shore is where the ground first stays 2 m above the profile's own water
level (the median at 100-200 m out). A point counts only where that is
clear: a flat water surface, a step that fits the samples, and ground at
least STEEP_M above the water 30 m inland of the found shore. On beaches
and quays the 2 m line climbs inland, and on high cliffs ArcticDEM smears
the cliff out over the water, so moves toward the sea are limited to
MAX_OUT_M (toward land: MAX_IN_M).

The moves are smoothed along the line (Gaussian, SIGMA_M) and shrink to
none where less than FULL_WEIGHT of evidence is near, so points without
evidence stay where OSM has them, and
they fade to nothing within EDGE_M of the tile's edges: a neighbour tile
meets the same coastline there. Where a moved line would cross itself (a
loop at the inside of a bend) or another line, the moves fade to none
around that place; a line still crossing keeps its OSM shape.

Lakes (also the large ones masked like the sea) get the same treatment on
all their rings, oriented with the water on the right. The water level is
each profile's own, so it need not be the sea's; a lake narrower than
about 2 x WATER_FROM_M gives no evidence (the profile reaches the far
shore) and only the smoothing acts on it. Rivers and docks stay as OSM
has them (a braided river's channels and bars give no clear shore, a
dock's quays are walls); lakes' moves fade where they would cross them.
"""
import math
import os

import numpy
from shapely import geometry, ops

import O4_File_Names as FNAMES
import O4_Geo_Utils as GEO
import O4_UI_Utils as UI

try:
    from osgeo import gdal
    gdal.UseExceptions()
    has_gdal = True
except ImportError:
    has_gdal = False

DENSE_M = 25.0        # densify the coastline to points at most this far apart
S_IN_M = 250.0        # profile: from this far inland
S_OUT_M = 200.0       # to this far out
S_STEP_M = 2.0
WATER_FROM_M = 100.0  # water level: median of the profile beyond this
WATER_STD_M = 1.5     # water surface flatter than this (no ice, no far shore)
LAND_ABOVE_M = 2.0    # land: this much above the water level
MAX_IN_M = 100.0      # largest move toward land
MAX_OUT_M = 20.0      # largest move toward the sea
MISFIT = 0.1          # share of profile samples the step may contradict
STEEP_M = 10.0        # ground this much above the water 30 m inland of it
SIGMA_M = 50.0        # smoothing along the line
FULL_WEIGHT = 2.0     # smoothing weight (about two found points) for a full move
EDGE_M = 300.0        # fade to no move within this distance of the tile edge
PRE_SIGMA_M = 40.0    # smoothing of OSM's line itself (its raster staircase)
MIN_SMOOTH_M = 300.0  # lines shorter than this (islets) are not smoothed
SIMPLIFY_M = 2.0      # drop points within this of the line through their neighbours
FIXED_SHARE = 0.5     # a water polygon this much covered by rivers stays put
CLEAR_M = 50.0        # no move this close to a place where a moved line crosses
FADE_M = 100.0        # then a fade back to the full move over this


################################################################################
def dem_sampler(path, lat, lon):
    """Bilinear sampler of a GeoTIFF in EPSG:4326, for points (n, 2) in
    tile coordinates (degrees from the tile's south-west corner); nan
    outside the file or on its no_data."""
    ds = gdal.Open(path)
    gt = ds.GetGeoTransform()
    band = ds.GetRasterBand(1)
    arr = band.ReadAsArray().astype(numpy.float64)
    nodata = band.GetNoDataValue()
    if nodata is not None:
        arr[arr == nodata] = numpy.nan
    ds = None
    return grid_sampler(arr, gt, lat, lon)


def grid_sampler(arr, gt, lat, lon):
    (ny, nx) = arr.shape

    def sample(pts):
        pts = numpy.asarray(pts, dtype=numpy.float64)
        # pixel centres: GDAL's geotransform is at the pixel corner
        fx = (pts[:, 0] + lon - gt[0]) / gt[1] - 0.5
        fy = (pts[:, 1] + lat - gt[3]) / gt[5] - 0.5
        x0 = numpy.floor(fx).astype(int)
        y0 = numpy.floor(fy).astype(int)
        out = numpy.full(len(pts), numpy.nan)
        ok = (x0 >= 0) & (y0 >= 0) & (x0 < nx - 1) & (y0 < ny - 1)
        (x0, y0, ax, ay) = (x0[ok], y0[ok], fx[ok] - x0[ok], fy[ok] - y0[ok])
        out[ok] = ((arr[y0, x0] * (1 - ax) + arr[y0, x0 + 1] * ax) * (1 - ay)
                   + (arr[y0 + 1, x0] * (1 - ax) + arr[y0 + 1, x0 + 1] * ax) * ay)
        return out
    return sample


################################################################################
def densify(xy, step):
    """The points of a line (metres) with points added so that no segment
    is longer than step; the original points are kept."""
    out = [xy[:1]]
    for (a, b) in zip(xy[:-1], xy[1:]):
        n = max(1, int(math.ceil(numpy.hypot(*(b - a)) / step)))
        t = (numpy.arange(1, n + 1) / n)[:, None]
        out.append(a + (b - a) * t)
    return numpy.concatenate(out)


def sea_normals(xy, closed):
    """Unit normals to the right of the line (OSM's coastline has the sea
    on its right), from the points' neighbours."""
    if closed:
        prev = numpy.roll(xy, 1, axis=0)
        nxt = numpy.roll(xy, -1, axis=0)
    else:
        prev = numpy.concatenate([xy[:1], xy[:-1]])
        nxt = numpy.concatenate([xy[1:], xy[-1:]])
    t = nxt - prev
    ln = numpy.hypot(t[:, 0], t[:, 1])
    ln[ln == 0] = 1
    return numpy.stack([t[:, 1], -t[:, 0]], 1) / ln[:, None]


_S = numpy.arange(-S_IN_M, S_OUT_M + S_STEP_M / 2, S_STEP_M)


def shore_step(h):
    """Where along a profile (heights at _S) the shore is, or None when the
    profile does not show it clearly."""
    sea = h[_S >= WATER_FROM_M]
    if numpy.isfinite(sea).mean() <= 0.5:
        return None
    level = numpy.nanmedian(sea)
    if not numpy.nanstd(sea) < WATER_STD_M:
        return None
    known = numpy.isfinite(h)
    water = numpy.where(known, h < level + LAND_ABOVE_M, False)
    land = known & ~water
    # cost of the shore at _S[i]: water inland of it plus land beyond it
    cost = (numpy.concatenate([[0], numpy.cumsum(water)])[:-1]
            + numpy.cumsum(land[::-1])[::-1])
    cand = numpy.where((_S >= -MAX_IN_M) & (_S <= MAX_OUT_M))[0]
    i = cand[numpy.argmin(cost[cand])]
    if cost[i] > MISFIT * known.sum():
        return None
    j = numpy.searchsorted(_S, _S[i] - 30)
    if not (numpy.isfinite(h[j]) and h[j] - level >= STEEP_M):
        return None
    return float(_S[i])


def _gauss_along(arc, a, vals, closed, length, sigma):
    """Per point of arc: the Gaussian-weighted mean of vals (rows) at a
    (increasing), and the total weight."""
    vals = numpy.asarray(vals, dtype=numpy.float64)
    if closed:
        a = numpy.concatenate([a - length, a, a + length])
        vals = numpy.concatenate([vals, vals, vals])
    reach = 4 * sigma
    mean = numpy.zeros((len(arc),) + vals.shape[1:])
    total = numpy.zeros(len(arc))
    for i0 in range(0, len(arc), 2048):
        q = arc[i0:i0 + 2048]
        (j0, j1) = numpy.searchsorted(a, [q[0] - reach, q[-1] + reach])
        if j1 <= j0:
            continue
        dist = numpy.abs(q[:, None] - a[None, j0:j1])
        w = numpy.exp(-0.5 * (dist / sigma) ** 2)
        w[dist > reach] = 0
        t = w.sum(1)
        total[i0:i0 + 2048] = t
        mean[i0:i0 + 2048] = (w @ vals[j0:j1].reshape(j1 - j0, -1)).reshape(
            (len(q),) + vals.shape[1:]) / numpy.maximum(t, 1e-12).reshape(
            (-1,) + (1,) * (vals.ndim - 1))
    return mean, total


def smooth_moves(arc, moves, closed, length):
    """Gaussian smoothing of the found moves (nan: none found) along the
    line, toward no move where they are few. arc is increasing."""
    got = numpy.isfinite(moves)
    if not got.any():
        return numpy.zeros(len(arc))
    (mean, total) = _gauss_along(arc, arc[got], moves[got], closed, length,
                                 SIGMA_M)
    # full move with FULL_WEIGHT of evidence or more, less toward none
    return mean * numpy.minimum(1.0, total / FULL_WEIGHT)


def _arc(xy, closed):
    seg = numpy.hypot(*numpy.diff(numpy.concatenate([xy, xy[:1]]) if closed
                                  else xy, axis=0).T)
    return numpy.concatenate([[0], numpy.cumsum(seg)])[:len(xy)], float(seg.sum())


def _plan(pts, sample, lat):
    """The densified points (metres), their sea normals and moves, for one
    line in tile coordinates."""
    kx = GEO.lon_to_m(lat + 0.5)
    ky = GEO.lat_to_m
    closed = len(pts) > 3 and numpy.allclose(pts[0], pts[-1])
    xy = densify(numpy.asarray(pts, dtype=numpy.float64) * [kx, ky], DENSE_M)
    if closed:
        xy = xy[:-1]
    (arc, length) = _arc(xy, closed)
    edge = numpy.minimum.reduce([xy[:, 0], kx - xy[:, 0], xy[:, 1], ky - xy[:, 1]])
    if not closed:
        # an open line's ends meet another line or the tile's edge: they stay
        edge = numpy.minimum(edge, numpy.minimum(arc, length - arc))
    fade = numpy.clip(edge / EDGE_M, 0, 1)[:, None]
    if length > MIN_SMOOTH_M:
        # OSM's coast here is often a staircase traced from a raster: its
        # steps cut through water and land; smoothed, it is the diagonal
        # the steps stand for
        (smooth, _) = _gauss_along(arc, arc, xy, closed, length, PRE_SIGMA_M)
        xy = xy + (smooth - xy) * fade
    n = sea_normals(xy, closed)
    h = numpy.empty((len(xy), len(_S)))
    for i0 in range(0, len(xy), 4096):
        prof = xy[i0:i0 + 4096, None, :] + n[i0:i0 + 4096, None, :] * _S[None, :, None]
        h[i0:i0 + 4096] = sample((prof / [kx, ky]).reshape(-1, 2)).reshape(-1, len(_S))
    moves = numpy.array([numpy.nan if (c := shore_step(row)) is None else c
                         for row in h])
    (arc, length) = _arc(xy, closed)
    d = smooth_moves(arc, moves, closed, length)
    # no move at the tile's edges, where the neighbour tile meets it
    d *= fade[:, 0]
    return {"xy": xy, "n": n, "d": d, "smoothed": bool(length > MIN_SMOOTH_M), "closed": closed, "arc": arc,
            "length": length, "found": int(numpy.isfinite(moves).sum()),
            "k": numpy.array([kx, ky]),
            "ends": numpy.asarray(pts, dtype=numpy.float64)[[0, -1]]}


def _coords(plan, damp=None, simplify=True):
    d = plan["d"] if damp is None else plan["d"] * damp
    new = plan["xy"] + plan["n"] * d[:, None]
    if plan["closed"]:
        new = numpy.concatenate([new, new[:1]])
    if simplify and len(new) > 2:
        # the densified points a straight stretch does not need; topology
        # kept (no new self-crossing), and a small ring stays a ring
        simple = numpy.asarray(geometry.LineString(new).simplify(
            SIMPLIFY_M, preserve_topology=True).coords)
        if len(simple) >= (4 if plan["closed"] else 2):
            new = simple
    new = new / plan["k"]
    if not plan["closed"]:
        # bit for bit, so that the line still meets its neighbour
        (new[0], new[-1]) = plan["ends"]
    return new


def snap_line(pts, sample, lat):
    """New points (tile coordinates) of one coastline line before any
    crossing check, how many of its points the DEM placed, and the moves."""
    plan = _plan(pts, sample, lat)
    return _coords(plan, simplify=False), plan["found"], plan["d"]


def _crossings(coords):
    """For lines given by their point arrays: per line, the indices of
    points next to a place where it crosses itself or another line (not
    neighbouring segments, not the shared end of two lines)."""
    import shapely
    (a, b, owner, idx) = ([], [], [], [])
    for (k, c) in enumerate(coords):
        if len(c) < 2:
            continue
        a.append(c[:-1])
        b.append(c[1:])
        owner.append(numpy.full(len(c) - 1, k))
        idx.append(numpy.arange(len(c) - 1))
    if not a:
        return {}
    (a, b) = (numpy.concatenate(a), numpy.concatenate(b))
    (owner, idx) = (numpy.concatenate(owner), numpy.concatenate(idx))
    segs = shapely.linestrings(numpy.stack([a, b], 1))
    tree = shapely.STRtree(segs)
    (i, j) = tree.query(segs, predicate="intersects")
    keep = i < j
    (i, j) = (i[keep], j[keep])
    same = owner[i] == owner[j]
    nseg = numpy.array([len(c) - 1 for c in coords])[owner[i]]
    gap = numpy.abs(idx[i] - idx[j])
    # neighbouring segments share a point; so do a ring's first and last
    closed = numpy.array([len(c) > 3 and numpy.allclose(c[0], c[-1]) for c in coords])
    near = same & ((gap <= 1) | (closed[owner[i]] & (gap == nseg - 1)))
    (i, j) = (i[~near], j[~near])
    bad = {}
    for (p, q) in zip(i, j):
        if owner[p] != owner[q]:
            # two lines may share an end point (where linemerge stopped)
            meet = shapely.intersection(segs[p], segs[q])
            ends = [tuple(coords[owner[p]][0]), tuple(coords[owner[p]][-1])]
            if meet.geom_type == "Point" and meet.coords[0] in ends:
                continue
        for s_ in (p, q):
            bad.setdefault(int(owner[s_]), set()).update(
                (int(idx[s_]), int(idx[s_]) + 1))
    return bad


def _snap_lines(lines, sample, lat, fixed=()):
    """Snap point arrays (tile coordinates; closed when the first point is
    repeated at the end) together: per line its new points, or None where
    it stays as it is, and a summary dict. Where a moved line crosses
    itself or another one, the moves fade to none around the place
    (CLEAR_M, then over FADE_M), a few times; a line still crossing keeps
    its shape. Lines whose index is in fixed do not move (their crossings
    with moved lines count)."""
    plans = [_plan(l, sample, lat) if len(l) >= 2 and k not in fixed else None
             for (k, l) in enumerate(lines)]
    damp = [None if p is None else numpy.ones(len(p["d"])) for p in plans]
    moving = [p is not None and (p["smoothed"] or (numpy.abs(p["d"]) >= 0.5).any())
              for p in plans]

    def current(scale=1.0, simplify=False):
        # unsimplified, so that crossing indices are the plan's points
        return [_coords(p, w * scale, simplify) if m else l
                for (l, p, w, m) in zip(lines, plans, damp, moving)]

    # crossings the input has itself (same densified points, unmoved) are
    # not ours
    original_bad = _crossings(current(0.0))
    damped = 0
    for _ in range(6):
        bad = _crossings(current())
        bad = {k: v for (k, v) in bad.items()
               if moving[k] and not v <= original_bad.get(k, set())}
        if not bad:
            break
        for (k, pts) in bad.items():
            p = plans[k]
            npt = len(p["d"])
            at = p["arc"][[min(i, npt - 1) for i in pts]]
            dist = numpy.abs(p["arc"][:, None] - at[None, :])
            if p["closed"]:
                dist = numpy.minimum(dist, p["length"] - dist)
            dist = dist.min(1)
            damp[k] *= numpy.clip((dist - CLEAR_M) / FADE_M, 0, 1)
            damped += 1
    reverted = 0
    bad = _crossings(current())
    for (k, v) in bad.items():
        if moving[k] and not v <= original_bad.get(k, set()):
            moving[k] = False
            reverted += 1
    out, moved, placed, points = [], [], 0, 0
    for (p, w, m, c) in zip(plans, damp, moving, current(simplify=True)):
        if p is not None:
            placed += p["found"]
            points += len(p["d"])
        out.append(c if m else None)
        if m:
            moved.append(p["d"] * w)
    d = numpy.concatenate(moved) if moved else numpy.zeros(0)
    big = numpy.abs(d) >= 5
    info = {"lines": len(lines), "points": points, "placed": placed,
            "moved_5m": int(big.sum()),
            "median_move": float(numpy.median(d[big])) if big.any() else 0.0,
            "damped": damped, "reverted": reverted}
    return out, info


def snap_coastline(coastline, sample, lat):
    """The coastline (a MultiLineString in tile coordinates, sea on the
    right) snapped to the DEM's shore, and a summary dict."""
    merged = ops.linemerge(coastline) if len(coastline.geoms) > 1 else coastline
    lines = list(merged.geoms) if hasattr(merged, "geoms") else [merged]
    (new, info) = _snap_lines([numpy.asarray(l.coords) for l in lines],
                              sample, lat)
    # a line with nothing to move stays exactly as OSM has it
    return geometry.MultiLineString(
        [l if c is None else geometry.LineString(c)
         for (l, c) in zip(lines, new)]), info


def _polygons(geom):
    if geom.is_empty:
        return []
    return list(geom.geoms) if hasattr(geom, "geoms") else [geom]


def snap_water(areas, sample, lat, fixed=()):
    """Water areas (Polygons or MultiPolygons in tile coordinates) snapped
    to the DEM's shore, in the same order, and a summary dict. All their
    rings are snapped together (crossings between them count); a polygon
    the moves would make invalid keeps its shape, and so does one mostly
    covered by the polygons in fixed (rivers)."""
    import shapely
    from shapely.geometry.polygon import orient
    pols = [[orient(p, sign=-1.0) for p in _polygons(a)] for a in areas]
    still = set()
    fixed = [f for f in fixed if not f.is_empty and f.area > 0]
    if fixed:
        tree = shapely.STRtree(fixed)
        for (i, ps) in enumerate(pols):
            for (j, p) in enumerate(ps):
                near = tree.query(p, predicate="intersects")
                if len(near) and sum(p.intersection(fixed[n]).area for n in near) \
                        >= FIXED_SHARE * p.area:
                    still.add((i, j))
    # outer rings clockwise, islands counter-clockwise: the water on the
    # right of every ring, as the sea is of the coastline
    rings, owner = [], []
    for (i, ps) in enumerate(pols):
        for (j, p) in enumerate(ps):
            for r in [p.exterior] + list(p.interiors):
                rings.append(numpy.asarray(r.coords)[:, :2])
                owner.append((i, j))
    (new, info) = _snap_lines(rings, sample, lat,
                              {k for (k, o) in enumerate(owner) if o in still})
    info["invalid"] = 0
    info["fixed"] = len(still)
    out = []
    k = 0
    for (i, ps) in enumerate(pols):
        kept = []
        for (j, p) in enumerate(ps):
            n = 1 + len(p.interiors)
            parts = new[k:k + n]
            k += n
            if all(c is None for c in parts):
                kept.append(p)
                continue
            cand = _valid_polygon(p, parts)
            if cand is None:
                kept.append(p)
                info["invalid"] += 1
            else:
                kept.append(cand)
        out.append(_like(areas[i], kept))
    return out, info


def _valid_polygon(p, parts):
    """The polygon p with its moved rings (parts: None where a ring did not
    move), or None if no valid one: rings that make it invalid (an island
    touching the shore in OSM crosses it once moved) get their OSM shape
    back, a few rounds."""
    old = [numpy.asarray(r.coords)[:, :2] for r in [p.exterior] + list(p.interiors)]
    parts = list(parts)
    for _ in range(4):
        rr = [o if c is None else c for (o, c) in zip(old, parts)]
        if all(len(r) >= 4 for r in rr):
            cand = geometry.Polygon(rr[0], rr[1:])
            if cand.is_valid and not cand.is_empty:
                return cand
        if all(c is None for c in parts):
            return None
        rings = [geometry.LinearRing(r) if len(r) >= 4 else None for r in rr]
        bad = {i for (i, c) in enumerate(parts) if c is not None
               and (rings[i] is None or not rings[i].is_simple)}
        moved = [i for (i, c) in enumerate(parts) if c is not None and i not in bad]
        for i in moved:
            for (j, r) in enumerate(rings):
                if j == i or r is None or j in bad or not rings[i].intersects(r):
                    continue
                # of two clashing rings one goes back: the moved one, or
                # the smaller one (an island before the lake's shore)
                if parts[j] is not None and j not in bad and r.length < rings[i].length:
                    bad.add(j)
                else:
                    bad.add(i)
                    break
        if not bad:
            # invalid in some other way: all rings back
            bad = {i for (i, c) in enumerate(parts) if c is not None}
        for i in bad:
            parts[i] = None
    return None


def _like(area, pols):
    if area.is_empty:
        return area
    if area.geom_type == "Polygon" and len(pols) == 1:
        return pols[0]
    return geometry.MultiPolygon(pols)


################################################################################
def arcticdem_file(tile):
    """The tile's ArcticDEM file (#172), made now if needed, or None."""
    import O4_ArcticDEM as ARCTIC
    import O4_DEM_Utils as DEM
    hgt = FNAMES.elevation_data("View", tile.lat, tile.lon)
    if not os.path.isfile(hgt):
        DEM.ensure_elevation("View", tile.lat, tile.lon)
    state = ARCTIC.ensure(tile.lat, tile.lon, hgt)
    if state == ARCTIC.NO_COVERAGE:
        return None
    if state != ARCTIC.OK:
        # not "no data": the coast kept as OSM has it would meet an
        # ArcticDEM mesh made by a later step 2 (#175's dark cliffs)
        raise RuntimeError("ArcticDEM could not be made for tile "
                           + FNAMES.short_latlon(tile.lat, tile.lon)
                           + ", which coast_snap_dem needs: run step 1 again")
    return ARCTIC.tile_file(tile.lat, tile.lon)


_SAMPLER = {}


def _tile_sampler(tile):
    """The tile's ArcticDEM sampler, read once for the sea and the lakes
    (None without ArcticDEM)."""
    key = (tile.lat, tile.lon)
    if key not in _SAMPLER:
        _SAMPLER.clear()
        path = arcticdem_file(tile)
        _SAMPLER[key] = (None if path is None
                         else dem_sampler(path, tile.lat, tile.lon))
    return _SAMPLER[key]


def apply(coastline, tile):
    """include_sea's hook: the coastline snapped when the tile asks for it
    and ArcticDEM covers it; else the coastline as it is."""
    if not getattr(tile, "coast_snap_dem", False) or coastline.is_empty:
        return coastline
    if not has_gdal:
        UI.lvprint(1, "    NOTE: coast_snap_dem needs Gdal, coastline kept.")
        return coastline
    sample = _tile_sampler(tile)
    if sample is None:
        UI.vprint(1, "    * No ArcticDEM for this tile, coastline kept as OSM has it.")
        return coastline
    (snapped, info) = snap_coastline(coastline, sample, tile.lat)
    UI.vprint(1, "    * Coastline snapped to ArcticDEM: {placed} of {points} points "
              "placed by it, {moved_5m} moved 5 m or more (median {median_move:+.0f} m, "
              "- toward land), {damped} crossing fix(es), {reverted} line(s) kept as "
              "OSM has them.".format(**info))
    return snapped


def apply_water(areas, tile, fixed=()):
    """include_water's hook: the water areas (list) snapped when the tile
    asks for it and ArcticDEM covers it; else as they are. Polygons mostly
    covered by those in fixed (rivers) stay as they are."""
    if (not getattr(tile, "coast_snap_dem", False) or not has_gdal
            or all(a.is_empty for a in areas)):
        return areas
    sample = _tile_sampler(tile)
    if sample is None:
        UI.vprint(1, "    * No ArcticDEM for this tile, water kept as OSM has it.")
        return areas
    (snapped, info) = snap_water(areas, sample, tile.lat, fixed)
    UI.vprint(1, "    * Lake shores snapped to ArcticDEM: {placed} of {points} points "
              "placed by it, {moved_5m} moved 5 m or more (median {median_move:+.0f} m, "
              "- toward land), {damped} crossing fix(es), {reverted} ring(s) and "
              "{invalid} polygon(s) kept as OSM has them; {fixed} river or dock "
              "polygon(s) left as they are.".format(**info))
    return snapped
