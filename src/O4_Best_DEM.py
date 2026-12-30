"""The best terrain model for each tile (#186).

Viewfinderpanoramas is as good as its sources: where J. de Ferranti used a
national model it is hard to beat, elsewhere it is old SRTM/NED work.
Measured 2026-12-13 (land RMSE, against lidar or IFSAR terrain models):

- Norway +61+006 vs Kartverket NHM (1 m lidar): Viewfinder 2.75 m, steep
  slopes (> 50 deg) 7.8 m; a mesh from NHM 0.97 m (lab174, 2026-12-11).
- Lauterbrunnen vs swissALTI3D: Viewfinder 3.3 m, cliffs 10.3 m.
- Alaska +61-150 vs USGS 3DEP 1/3" (5 m IFSAR): Viewfinder 12.4 m, 7.7 m
  even on flat ground; Copernicus GLO-30 5.6 m.
- Kuujjuaq +58-066 vs NRCan MRDEM-30: Viewfinder 3.5 m (a difference,
  not an error: nothing shows MRDEM is the better of the two).
- GLO-30 (a surface model: forest and buildings in it) is worse than
  Viewfinder in Norway (6.9 m) and the Alps (28.8 m): no default.

So per tile, in this order, every source whose area holds the tile and
that has data there:
- Kartverket NHM (Norway, 1 m lidar terrain, open WCS);
- USGS 3DEP 1/3" (Alaska from 5 m IFSAR, the USA, Hawaii, Puerto Rico);
- (NRCan MRDEM-30 DTM is read but not in ORDER: on British Columbia's
  steep coast its shore lies 30-150 m inland of the photo's on every
  sample checked, 2026-12-13, coast190/RESULT.md; Canada keeps
  Viewfinder: ArcticDEM is a surface model and its boreal forest
  reaches 60-68 N);
- ArcticDEM (#172; Greenland, Iceland, Faroes, Svalbard, Jan Mayen:
  little forest, and Greenland's HGTs are 11-19 m off);
- the Viewfinder HGT for what is left.
A source fills only the gaps of the ones before it. USGS reaches tens of
kilometres into Canada with older data (+60-141: 32 m RMSE against
MRDEM there): where it lies inside another country of the borders file
(Extents/Borders/us_canada.geojson, Natural Earth, simplified to about
500 m) it is not used, and Viewfinder fills. Not "only inside its own
country": that outline leaves out the sea and cuts the coast (+60-148:
76 % of USGS's samples outside it). Across the border USGS fades out
over BORDER_FADE_M inside the other country (it has data there): on the
St Elias border the two models are offset on steep slopes, and the step
between them changes sign within a few samples, so no measured step
could remove the cliff (+60-141: 297 m at p99 before the fade). Where it does, the
step between them (datum, age, resolution) is spread into the gap and
fades over FILL_SIGMA_M, so no wall stands at a coverage edge; the better
source's own samples are never changed.

Written once per tile as Elevation_data/<block>/<tile>_Best.tif on
ArcticDEM's grid (0.5" north-south, the same metres east-west, sample
centres on the tile's edges); a tile none of them covers gets a
"_Best.none" marker and reads its Viewfinder HGT. Heights are above the
national or EGM96 geoid (NN2000, NAVD88, CGVD2013 are within ~1-2 m of
it; the blend absorbs the steps).
"""
import os
import shutil
import tempfile
import time

import numpy
import requests

import O4_ArcticDEM as ARCTIC
import O4_File_Names as FNAMES
import O4_UI_Utils as UI

try:
    from osgeo import gdal
    gdal.UseExceptions()
    has_gdal = True
except ImportError:
    has_gdal = False

NODATA = ARCTIC.NODATA
OK, NO_COVERAGE, FAILED = "ok", "no coverage", "failed"
MIN_COVERAGE = 0.02
FILL_SIGMA_M = 300.0
SEA_MAX = 0.5  # the filling source at or below this is sea: left as it is

NHM_WCS = (
    "https://wcs.geonorge.no/skwms1/wcs.hoyde-dtm-nhm-25833?service=WCS"
    "&version=1.0.0&request=GetCoverage&coverage=nhm_dtm_topo_25833"
    "&crs=EPSG:4326&response_crs=EPSG:4326&bbox={},{},{},{}"
    "&width={}&height={}&format=GeoTIFF")
# A whole tile at once times out (504 after 30 s); 1/8 degree answers in
# ~4 s.
NHM_SPLIT = 8
NHM_PX = 1350
# #237: the grid has sample centres on the tile's edges, so an edge cell's
# average reaches half a cell beyond the tile. Read only inside the tile,
# each of two neighbours averaged its own half: ENRA's shared column at
# 15.0 E differed by 4.7 m at p99 (rows 10-15 m). The outer pieces reach
# NHM_MARGIN_PX source pixels (1/10800 deg each) beyond, on the source's
# own grid, so both neighbours average the same pixels.
NHM_MARGIN_PX = 16
# raised with any change to what a Best file holds: an older file is made
# again at the tile's next step 1
BEST_RULES = 237
BEST_TAG = "O4_BEST_RULES"
# The service is down for minutes at times: on 2026-12-16 it answered 504
# from 08:12 to at least 08:17, and the 2.5 min of waits of 5 tries cost two
# tiles of the rebuild (+61+006, +66+015). 8 tries wait 14 min in all.
NHM_TRIES = 8
NHM_WAIT = 30  # s, times the try's number
USGS_13 = ("https://prd-tnm.s3.amazonaws.com/StagedProducts/Elevation/13/"
           "TIFF/current/{t}/USGS_13_{t}.tif")
MRDEM_DTM = ("https://canelevation-dem.s3.ca-central-1.amazonaws.com/"
             "mrdem-30/mrdem-30-dtm.tif")

# (lon0, lat0, lon1, lat1): where a source is asked at all
AREAS = {
    "Kartverket": [(4, 57, 32, 72)],
    "USGS": [(-180, 51, -129, 72), (172, 51, 180, 54), (-125, 24, -66, 50),
             (-161, 18, -154, 23), (-68, 17, -64, 19)],
    "MRDEM": [(-141, 41, -52, 84)],
    "ArcticDEM": [(-74, 59, -10, 84), (-25, 63, -13, 67), (-8, 61, -6, 63),
                  (10, 76, 34, 81), (-10, 70, -7, 72)],
}
ORDER = ("Kartverket", "USGS", "ArcticDEM")  # (MRDEM: see above)
# the country a source is first in (the ADM0_A3 code in the borders file)
HOME = {"USGS": "USA", "MRDEM": "CAN"}
COUNTRIES = ("USA", "CAN")  # those in BORDERS
BORDER_FADE_M = 1000.0
BORDERS = os.path.join(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))), "Extents", "Borders", "us_canada.geojson")


def tile_file(lat, lon):
    return FNAMES.base_file_name(lat, lon) + "_Best.tif"


def no_coverage_file(lat, lon):
    return FNAMES.base_file_name(lat, lon) + "_Best.none"


def sources_for(lat, lon):
    """The sources whose areas hold some of tile (lat, lon), in order."""
    out = []
    for name in ORDER:
        for (lon0, lat0, lon1, lat1) in AREAS[name]:
            if lon < lon1 and lon + 1 > lon0 and lat < lat1 and lat + 1 > lat0:
                out.append(name)
                break
    return out


def _warp(src, bounds, nx, ny, alg, src_nodata=None):
    ds = gdal.Warp("", src, format="MEM", dstSRS="EPSG:4326",
                   outputBounds=bounds, width=nx, height=ny,
                   resampleAlg=alg, srcNodata=src_nodata,
                   dstNodata=numpy.nan, outputType=gdal.GDT_Float32)
    return ds.GetRasterBand(1).ReadAsArray()


def _url(u):
    return u if os.path.isfile(u) else "/vsicurl/" + u


def _usgs_name(lat, lon):
    return ("n" if lat >= 0 else "s") + str(abs(lat + 1)).zfill(2) + (
        "w" if lon < 0 else "e") + str(abs(lon)).zfill(3)


def _read_usgs(lat, lon, bounds, nx, ny, view, session):
    url = USGS_13.format(t=_usgs_name(lat, lon))
    if not os.path.isfile(url):
        r = session.head(url, timeout=60)
        if r.status_code in (403, 404):
            return None  # no 1/3" file for this tile
        r.raise_for_status()
    return _warp(_url(url), bounds, nx, ny, "average", -999999)


def _read_mrdem(lat, lon, bounds, nx, ny, view, session):
    return _warp(_url(MRDEM_DTM), bounds, nx, ny, "bilinear", -32767)


def _nhm_chunk(b, px, session):
    """One WCS answer as a GeoTIFF's bytes (retried: the service answers
    504 at times, for minutes). px: the size, or (width, height). None
    where the service has nothing: a box wholly outside its area is refused
    ("parameter BBOX is invalid"), one partly inside is answered. Taken for
    an outage, +60+004, +57+008..012, +71+024..028 and their neighbours
    never got a terrain (#295)."""
    (w, h) = px if isinstance(px, tuple) else (px, px)
    url = NHM_WCS.format(*b, w, h)
    last = None
    refused = 0
    for attempt in range(NHM_TRIES):
        try:
            r = session.get(url, timeout=300)
            if r.status_code == 200 and r.content[:2] in (b"II", b"MM"):
                return r.content
            if r.status_code == 200 and b"BBOX is invalid" in r.content:
                refused += 1
                if refused == 2:  # not a slip of the service
                    return None
                continue
            last = "HTTP {} {}".format(r.status_code, r.content[:60])
        except requests.RequestException as e:
            last = e
        if attempt + 1 < NHM_TRIES:
            time.sleep(NHM_WAIT * (attempt + 1))
    raise RuntimeError("Kartverket WCS: {}".format(last))


def nhm_pieces(lat, lon):
    """[(i, j, bbox, (width, height))]: the WCS pieces of a tile, the
    outer ones NHM_MARGIN_PX source pixels beyond its edges (#237)."""
    step = 1 / NHM_SPLIT
    m = NHM_MARGIN_PX / (NHM_PX * NHM_SPLIT)
    last = NHM_SPLIT - 1
    out = []
    for i in range(NHM_SPLIT):
        for j in range(NHM_SPLIT):
            (w0, w1) = (m if j == 0 else 0, m if j == last else 0)
            (s0, s1) = (m if i == 0 else 0, m if i == last else 0)
            b = (lon + j * step - w0, lat + i * step - s0,
                 lon + (j + 1) * step + w1, lat + (i + 1) * step + s1)
            px = (NHM_PX + NHM_MARGIN_PX * ((j == 0) + (j == last)),
                  NHM_PX + NHM_MARGIN_PX * ((i == 0) + (i == last)))
            out.append((i, j, b, px))
    return out


def _read_kartverket(lat, lon, bounds, nx, ny, view, session):
    """NHM at 1/10800 degree in 1/8 degree pieces, averaged to the grid.
    The service has no no-data value: outside Norway it answers 0, like
    the sea. So 0 m where the HGT has land is no data; before the pieces,
    a few small probes on the HGT's land tell whether Norway is there."""
    land = numpy.argwhere(numpy.nan_to_num(view) > 50)
    if land.size:
        picks = land[numpy.linspace(0, len(land) - 1, 6).astype(int)]
        hit = False
        for (j, i) in picks:
            (x, y) = (bounds[0] + (i + 0.5) / nx * (bounds[2] - bounds[0]),
                      bounds[3] - (j + 0.5) / ny * (bounds[3] - bounds[1]))
            data = _nhm_chunk((x - 0.002, y - 0.001, x + 0.002, y + 0.001),
                              8, session)
            if data is not None and _tif_max(data) > 1:
                hit = True
                break
        if not hit:
            return None
    tmp = tempfile.mkdtemp(prefix="o4_nhm_")
    try:
        files = []
        for (i, j, b, px) in nhm_pieces(lat, lon):
            f = os.path.join(tmp, "{}_{}.tif".format(i, j))
            data = _nhm_chunk(b, px, session)
            if data is None:
                _zero_tif(f, b, px)  # as the service answers beside it
            else:
                with open(f, "wb") as out:
                    out.write(data)
            files.append(f)
        vrt = gdal.BuildVRT("", files)
        a = _warp(vrt, bounds, nx, ny, "average")
        # The same without the 0s: on land a 0 is no data, and a cell on
        # the edge of NHM's coverage averaged with them came out at a
        # fraction of the height (#230: 520 m / 6 on a lake of +66+015, a
        # one-cell seam the mesh followed 430 m down)
        a_land = _warp(vrt, bounds, nx, ny, "average", 0)
        vrt = None
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    # 0 m where the HGT has land: outside Norway, not sea
    land = numpy.nan_to_num(view) > SEA_MAX + 2
    a[land] = a_land[land]
    return a


def _zero_tif(path, b, px):
    """A piece of 0 m, like the service's answer outside Norway."""
    from osgeo import osr
    (w, h) = px
    ds = gdal.GetDriverByName("GTiff").Create(path, w, h, 1,
                                              gdal.GDT_Float32)
    ds.SetGeoTransform((b[0], (b[2] - b[0]) / w, 0,
                        b[3], 0, -(b[3] - b[1]) / h))
    srs = osr.SpatialReference()
    srs.ImportFromEPSG(4326)
    ds.SetProjection(srs.ExportToWkt())
    ds = None


def _tif_max(data):
    path = "/vsimem/o4_nhm_probe.tif"
    gdal.FileFromMemBuffer(path, data)
    try:
        return float(numpy.nanmax(gdal.Open(path).ReadAsArray()))
    finally:
        gdal.Unlink(path)


def _read_arcticdem(lat, lon, bounds, nx, ny, view, session, hgt=None):
    state = ARCTIC.ensure(lat, lon, hgt)
    if state == ARCTIC.NO_COVERAGE:
        return None
    if state != ARCTIC.OK:
        # a failed download is not "no data": as no data, a tile with
        # ArcticDEM as its only source got the permanent _Best.none marker
        raise RuntimeError("ArcticDEM could not be made for this tile")
    return _warp(ARCTIC.tile_file(lat, lon), bounds, nx, ny, "near",
                 ARCTIC.NODATA)


def foreign_mask(country, bounds, nx, ny):
    """True on the grid's samples inside another country of BORDERS."""
    mask = numpy.zeros((ny, nx), bool)
    for other in COUNTRIES:
        if other != country:
            mask |= home_mask(other, bounds, nx, ny)
    return mask


def home_mask(country, bounds, nx, ny):
    """True on the grid's samples inside the country (BORDERS)."""
    from osgeo import ogr
    src = ogr.Open(BORDERS)
    if src is None:
        raise RuntimeError("no borders file " + BORDERS)
    layer = src.GetLayer(0)
    layer.SetAttributeFilter("country = '{}'".format(country))
    ds = gdal.GetDriverByName("MEM").Create("", nx, ny, 1, gdal.GDT_Byte)
    ds.SetGeoTransform((bounds[0], (bounds[2] - bounds[0]) / nx, 0,
                        bounds[3], 0, -(bounds[3] - bounds[1]) / ny))
    ds.SetProjection(_wkt4326())
    gdal.RasterizeLayer(ds, [1], layer, burn_values=[1])
    return ds.GetRasterBand(1).ReadAsArray().astype(bool)


READERS = {"Kartverket": _read_kartverket, "USGS": _read_usgs,
           "MRDEM": _read_mrdem, "ArcticDEM": _read_arcticdem}


def _blur(a, r):
    """Three box means of width 2r+1 along both axes (~ a Gaussian of
    sigma r / 1.2); edges see the nearest value."""
    for axis in (0, 1):
        for _ in range(3):
            p = numpy.pad(a, [(r + 1, r) if k == axis else (0, 0)
                              for k in range(2)], mode="edge")
            c = numpy.cumsum(p, axis=axis, dtype=numpy.float64)
            n = a.shape[axis]
            hi = numpy.take(c, numpy.arange(2 * r + 1, 2 * r + 1 + n), axis)
            lo = numpy.take(c, numpy.arange(0, n), axis)
            a = ((hi - lo) / (2 * r + 1)).astype(numpy.float32)
    return a


def fill(hi, lo, m_px, lo_ref=None):
    """hi where it has data; in its gaps lo, raised or lowered by the step
    between them at the gap's edge, fading into the gap (FILL_SIGMA_M).
    Sea in lo (<= SEA_MAX) stays as it is. lo_ref: the source lo was cut
    from (lo restricted to a country), to measure the step on where they
    overlap; lo itself would meet hi only edge to edge, with no step
    measured and a cliff left at the border (+60-141: 172 m p99)."""
    if lo_ref is None:
        lo_ref = lo
    have = numpy.isfinite(hi) & numpy.isfinite(lo_ref)
    gap = ~numpy.isfinite(hi)
    if not gap.any():
        return hi
    r = max(1, int(round(FILL_SIGMA_M * 1.2 / m_px)))
    w = _blur(have.astype(numpy.float32), r)
    s = _blur(numpy.where(have, hi - lo_ref, 0).astype(numpy.float32), r)
    step = numpy.where(w > 1e-3, s / numpy.maximum(w, 1e-3), 0)
    fade = numpy.clip(w * 2, 0, 1)
    out = numpy.array(hi, dtype=numpy.float32)
    lo_gap = lo[gap]
    out[gap] = numpy.where(lo_gap > SEA_MAX,
                           lo_gap + (step * fade)[gap], lo_gap)
    return out


def border_fade(out, whole, foreign, m_px):
    """out where foreign is False; inside the other country (foreign) a
    cross-fade from whole (the source cut at the border) to out over
    BORDER_FADE_M, where both have data."""
    r = max(1, int(round(BORDER_FADE_M / 3 / m_px)))
    t = numpy.clip(2 * _blur((~foreign).astype(numpy.float32), r), 0, 1)
    t = t * t * (3 - 2 * t)
    band = foreign & (t > 0) & numpy.isfinite(whole) & numpy.isfinite(out)
    out = numpy.array(out, dtype=numpy.float32)
    out[band] = t[band] * whole[band] + (1 - t[band]) * out[band]
    return out


def make_tile(lat, lon, hgt_file, session=None):
    """Write the tile's Best GeoTIFF. Returns OK, NO_COVERAGE (only the
    HGT has data: nothing written) or FAILED."""
    if not has_gdal:
        UI.lvprint(1, "    ERROR: the Best terrain source needs Gdal.")
        return FAILED
    session = session or ARCTIC._session()
    gdal.SetConfigOption("GDAL_DISABLE_READDIR_ON_OPEN", "EMPTY_DIR")
    (nx, ny) = ARCTIC.tile_grid(lat)
    bounds = ARCTIC._bounds(lat, lon, nx, ny)
    m_px = 111320.0 / (ny - 1)
    tile = FNAMES.short_latlon(lat, lon)
    try:
        view = _warp(hgt_file, bounds, nx, ny, "bilinear", NODATA)
        layers = []  # (name, array, whole source)
        crossfades = []  # (whole source, foreign mask)
        for name in sources_for(lat, lon):
            kw = {"hgt": hgt_file} if name == "ArcticDEM" else {}
            a = READERS[name](lat, lon, bounds, nx, ny, view, session, **kw)
            if a is None:
                continue
            if name in HOME:
                foreign = foreign_mask(HOME[name], bounds, nx, ny)
                layers.append((name, numpy.where(foreign, numpy.nan, a), a))
                if foreign.any():
                    crossfades.append((a, foreign))
            else:
                layers.append((name, a, a))
        out = None
        used = []
        for (name, a, whole) in layers:
            share = float(numpy.isfinite(a).mean())
            if share < (MIN_COVERAGE if out is None else MIN_COVERAGE / 10):
                continue
            new = share if out is None else float(
                (numpy.isfinite(a) & ~numpy.isfinite(out)).mean())
            if out is not None and new < MIN_COVERAGE / 10:
                continue
            used.append("{} {:.0%}".format(name, new))
            out = a if out is None else fill(out, a, m_px, whole)
            if numpy.isfinite(out).all():
                break
        if out is None:
            return NO_COVERAGE
        rest = float((~numpy.isfinite(out)).mean())
        out = fill(out, view, m_px)
        for (whole, foreign) in crossfades:
            out = border_fade(out, whole, foreign, m_px)
        if rest >= 0.005:  # a few edge samples: not worth naming
            used.append("Viewfinder {:.0%}".format(rest))
        out[~numpy.isfinite(out)] = NODATA
        path = tile_file(lat, lon)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = FNAMES.temp_path_for(path)
        drv = gdal.GetDriverByName("GTiff")
        ds = drv.Create(tmp, nx, ny, 1, gdal.GDT_Float32,
                        ["COMPRESS=DEFLATE", "PREDICTOR=3", "TILED=YES"])
        ds.SetGeoTransform((bounds[0], 1 / (nx - 1), 0, bounds[3], 0,
                            -1 / (ny - 1)))
        ds.SetProjection(_wkt4326())
        ds.SetMetadataItem(BEST_TAG, str(BEST_RULES))
        band = ds.GetRasterBand(1)
        band.SetNoDataValue(NODATA)
        band.WriteArray(out.astype(numpy.float32))
        ds = None
        # a neighbour's worker in a parallel batch may make this
        # tile's file at the same time, and read it (#239)
        FNAMES.finish_temp_file(tmp, path)
        # in the log: a tile with more Viewfinder than its neighbours had
        # a source missing when made (review 2026-12-23, finding 5)
        UI.lvprint(1, "    Best terrain for tile", tile + ":",
                   ", ".join(used) + ".")
        return OK
    except (requests.RequestException, RuntimeError, OSError,
            ValueError, KeyError) as e:
        UI.lvprint(1, "    ERROR: the Best terrain for tile", tile,
                   "could not be made", f"({type(e).__name__}: {e})")
        return FAILED


def _wkt4326():
    from osgeo import osr
    srs = osr.SpatialReference()
    srs.ImportFromEPSG(4326)
    return srs.ExportToWkt()


def file_rules(path):
    """The BEST_RULES a Best file was made by (0: before #237 or
    unreadable)."""
    if not has_gdal:
        return BEST_RULES  # nothing could make it again
    try:
        return int(gdal.Open(path).GetMetadataItem(BEST_TAG) or 0)
    except (RuntimeError, ValueError, TypeError):
        return 0


def ensure(lat, lon, hgt_file, info_only=False):
    """OK if the tile's Best file is there (made now if needed),
    NO_COVERAGE if only Viewfinder has data for it, FAILED otherwise.
    info_only never downloads. A file made by older rules (BEST_RULES) is
    made again, unless info_only."""
    if os.path.isfile(tile_file(lat, lon)) and (
            info_only or file_rules(tile_file(lat, lon)) >= BEST_RULES):
        return OK
    if os.path.isfile(no_coverage_file(lat, lon)) or info_only:
        return NO_COVERAGE
    if not sources_for(lat, lon):
        state = NO_COVERAGE
    else:
        state = make_tile(lat, lon, hgt_file)
    if state == NO_COVERAGE:
        try:
            os.makedirs(os.path.dirname(no_coverage_file(lat, lon)),
                        exist_ok=True)
            with open(no_coverage_file(lat, lon), "w") as f:
                f.write("Only Viewfinderpanoramas has data for this tile\n")
            # #270: the marker is for good (only its deletion asks
            # again); logged, so a chunk's check sees a new one, which a
            # service answering nothing for a while could have written
            # (review 2026-12-23, main 5)
            UI.lvprint(0, "   NOTE: no-coverage marker written:",
                       no_coverage_file(lat, lon), "-", "Only Viewfinderpanoramas has data for this tile.")
        except OSError:
            pass
    return state
