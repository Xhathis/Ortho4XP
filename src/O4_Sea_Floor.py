"""The sea floor X-Plane 12 draws its water over (#206).

An XP12 DSF carries a raster "sea_level", the sea floor's elevation (MSL
metres, the sea negative), which Ortho4XP copies from the tile's Global
Scenery DSF. Each water vertex has two values: the fetch ratio (wave
size, 1 open ocean, 0 a pond) and the depth ratio (0 the vertex's own
elevation, 1 the raster's floor; 0 on the coast).

Laminar's raster is not a survey: at +18-065 and +66+013 it is a ramp from
the shore (about 5 m per 100 m) to a floor of 50 m, which it keeps
everywhere else (+18-065: the median of its sea cells is 50 m where ETOPO
has 0-10 m over the Virgin Islands' banks). Its fetch ratio is that depth
divided by 50 (r 0.97 over 39,275 vertices). Ortho4XP wrote the fetch
ratio as 1 everywhere: open ocean waves up to every beach.

With sea_bathymetry on, the raster's sea cells take the measured depth:
EMODnet's DTM (3.75", about 115 m; European seas, the North Atlantic to
70.5 W, Iceland, Greenland; read from its WCS per tile and kept as
Elevation_data/<block>/<tile>_EMOD.tif) where it has a value, NOAA ETOPO
2022 15" (O4_Sea_Depth) elsewhere. EMODnet's grid reaches the Caribbean
too, but there it is GEBCO's smooth fill with few surveys (+18-065: 200 m
holes on a 40 m bank, a straight survey edge at Anegada), while ETOPO has
NOAA's coastal surveys of Puerto Rico and the Virgin Islands: EMODnet is
used from EMOD_MIN_LAT north only. Depths stop at
DEPTH_CAP, the deepest Laminar's rasters hold. The fetch ratio follows
Laminar's rule from that depth. Changes the DSF only (step 3); the
textures are untouched.

A sea cell is one where Laminar's raster has a floor below its elevation,
at sea level (elevation up to SEA_ELEV) and where the survey has sea: a
narrow fjord the survey counts as land keeps Laminar's ramp, and lakes
keep Laminar's floor.
"""
import math
import os

import numpy

import O4_File_Names as FNAMES
import O4_Sea_Depth as DEPTH
import O4_UI_Utils as UI

try:
    from osgeo import gdal
    gdal.UseExceptions()
    has_gdal = True
except ImportError:
    has_gdal = False

sea_bathymetry = False

DEPTH_CAP = 50.0   # m; Laminar's rasters never go deeper
FETCH_DEPTH = 50.0  # m; Laminar's fetch ratio is its depth over this
SEA_ELEV = 2.0     # m; a raster cell this high or lower can be sea
SURVEY_SEA = -0.5  # m; the survey's sea: its elevation below this
EMOD_BOUNDS = (-70.5, 11.0, 43.0, 90.0)  # lon, lat, lon, lat
EMOD_MIN_LAT = 25.0  # deg; the Canaries and north
EMOD_URL = ("https://ows.emodnet-bathymetry.eu/wcs?service=WCS&version=2.0.1"
            "&request=GetCoverage&coverageId=emodnet__mean&format=image/tiff"
            "&subset=Lat({:.4f},{:.4f})&subset=Long({:.4f},{:.4f})")
EMOD_MARGIN = 0.02  # deg around the tile (the raster's edge posts)

_failed = set()


def emod_file(lat, lon):
    return FNAMES.base_file_name(lat, lon) + "_EMOD.tif"


def in_emodnet(lat, lon):
    """True if tile (lat, lon) lies in EMODnet's grid, wholly or in part,
    from EMOD_MIN_LAT north."""
    (w, s, e, n) = EMOD_BOUNDS
    s = max(s, EMOD_MIN_LAT)
    return lon + 1 > w and lon < e and lat + 1 > s and lat < n


def _fetch_emodnet(lat, lon, session=None):
    """Download the tile's EMODnet extract (atomic write); True if done."""
    import requests
    from O4_Version import version
    m = EMOD_MARGIN
    url = EMOD_URL.format(lat - m, lat + 1 + m, lon - m, lon + 1 + m)
    s = session or requests.Session()
    r = s.get(url, timeout=(30, 300),
              headers={"User-Agent": f"Ortho4XP/{version}"
                       " (https://github.com/Xhathis/Ortho4XP)"})
    if r.status_code != 200 or not r.content.startswith((b"II", b"MM")):
        raise OSError(f"EMODnet answered {r.status_code}"
                      f" ({r.headers.get('Content-Type', '?')})")
    path = emod_file(lat, lon)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    raw = FNAMES.temp_path_for(path) + ".raw.tif"
    tmp = FNAMES.temp_path_for(path)
    try:
        with open(raw, "wb") as f:
            f.write(r.content)
        # compressed: WCS sends 32 bit floats uncompressed (9 MB a tile)
        gdal.Translate(tmp, raw, format="GTiff",
                       creationOptions=["COMPRESS=DEFLATE", "PREDICTOR=3"])
        os.replace(tmp, path)
    finally:
        for p in (raw, tmp):
            try:
                os.remove(p)
            except OSError:
                pass
    return True


def _emodnet(lat, lon):
    """(array, geotransform) of the tile's EMODnet extract (MSL m, NaN
    where EMODnet has none), or None (outside its grid, or failed: logged
    once per run, ETOPO alone is used then)."""
    if not in_emodnet(lat, lon) or (lat, lon) in _failed:
        return None
    path = emod_file(lat, lon)
    try:
        if not os.path.isfile(path):
            if not has_gdal:
                raise RuntimeError("no Gdal")
            _fetch_emodnet(lat, lon)
        ds = gdal.Open(path)
        arr = ds.GetRasterBand(1).ReadAsArray().astype(numpy.float32)
        gt = ds.GetGeoTransform()
        ds = None
    except Exception as e:  # requests, Gdal and OS errors alike
        _failed.add((lat, lon))
        try:
            os.remove(path)  # a cut file is fetched again by the next run
        except OSError:
            pass
        UI.lvprint(1, "   WARNING: no EMODnet depth for tile",
                   FNAMES.short_latlon(lat, lon),
                   f"({type(e).__name__}: {e}): ETOPO's is used.")
        return None
    return (arr, gt)


def _sample(arr, gt, lat, lon):
    """arr (north up, geotransform gt) at the latitudes (rows) and
    longitudes (columns) given, bilinear; NaN outside it."""
    (h, w) = arr.shape
    c = (lon - gt[0]) / gt[1] - 0.5
    r = (lat - gt[3]) / gt[5] - 0.5
    inside_c = (c >= 0) & (c <= w - 1)
    inside_r = (r >= 0) & (r <= h - 1)
    c = numpy.clip(c, 0, w - 1.000001)
    r = numpy.clip(r, 0, h - 1.000001)
    (c0, r0) = (c.astype(int), r.astype(int))
    (fc, fr) = ((c - c0)[None, :], (r - r0)[:, None])
    top = arr[r0][:, c0] * (1 - fc) + arr[r0][:, c0 + 1] * fc
    bottom = arr[r0 + 1][:, c0] * (1 - fc) + arr[r0 + 1][:, c0 + 1] * fc
    out = top * (1 - fr) + bottom * fr
    out[~inside_r, :] = numpy.nan
    out[:, ~inside_c] = numpy.nan
    return out


def survey(lat, lon, lats, lons):
    """The sea floor's elevation (MSL m) at those latitudes (rows) and
    longitudes (columns): EMODnet's where it has one, else ETOPO's; NaN
    where neither has; None if neither can be had for the tile."""
    out = None
    em = _emodnet(lat, lon)
    if em is not None:
        out = _sample(em[0], em[1], lats, lons)
    if out is None or numpy.isnan(out).any():
        g = DEPTH._grid(lat, lon,
                        "its sea floor stays Global Scenery's where"
                        " EMODnet has none.")
        if g is not None:
            (a, b) = g
            gt = (b[0], (b[2] - b[0]) / a.shape[1], 0,
                  b[3], 0, -(b[3] - b[1]) / a.shape[0])
            et = _sample(a, gt, lats, lons)
            out = et if out is None else numpy.where(numpy.isnan(out),
                                                     et, out)
    return out


def sea_floor(lat, lon, elev, bathy):
    """Laminar's raster bathy (int16, rows from the south, post-centric,
    as elev, its elevation raster) with the survey's floor in its sea
    cells (int16, same shape); bathy itself if no survey. Logs the share
    taken."""
    (h, w) = bathy.shape
    lats = lat + numpy.arange(h) / (h - 1)
    lons = lon + numpy.arange(w) / (w - 1)
    # survey() wants rows from the north
    floor = survey(lat, lon, lats[::-1], lons)
    if floor is None:
        return bathy
    floor = floor[::-1]
    sea = (bathy < elev) & (elev <= SEA_ELEV)
    take = sea & numpy.isfinite(floor) & (floor < SURVEY_SEA)
    new = numpy.clip(numpy.round(numpy.nan_to_num(floor)), -DEPTH_CAP, -1)
    out = numpy.where(take, new, bathy).astype(numpy.int16)
    if sea.any():
        UI.vprint(1, "     Sea floor from the survey for",
                  f"{100 * take.sum() / sea.sum():.0f}% of the sea cells.")
    return out


class Floor:
    """The tile's final elevation and sea floor rasters, for the fetch
    ratio of its water vertices."""

    def __init__(self, lat, lon):
        (self.lat, self.lon) = (lat, lon)
        self.depth = None

    def sea_floor(self, elev, bathy):
        return sea_floor(self.lat, self.lon, elev, bathy)

    def keep(self, elev, bathy):
        """The rasters as written in the DSF (rows from the south)."""
        self.depth = (elev.astype(numpy.float32)
                      - bathy.astype(numpy.float32))

    def fetch(self, lon, lat):
        """Fetch ratio (0-1) at a vertex: the depth there over
        FETCH_DEPTH, as Laminar's; 1 without rasters (as before)."""
        if self.depth is None:
            return 1.0
        (h, w) = self.depth.shape
        c = min(max((lon - self.lon) * (w - 1), 0.0), w - 1.000001)
        r = min(max((lat - self.lat) * (h - 1), 0.0), h - 1.000001)
        (c0, r0) = (int(c), int(r))
        (fc, fr) = (c - c0, r - r0)
        d = self.depth
        v = ((d[r0, c0] * (1 - fc) + d[r0, c0 + 1] * fc) * (1 - fr)
             + (d[r0 + 1, c0] * (1 - fc) + d[r0 + 1, c0 + 1] * fc) * fr)
        return min(max(float(v) / FETCH_DEPTH, 0.0), 1.0)


def raster_info(bINFO):
    """(bpp, flags, width, height, scale, offset) of a DSF DEMI atom's
    data, or None if it is not one."""
    import struct
    if len(bINFO) != 20:
        return None
    (_, bpp, flags, w, h, scale, offset) = struct.unpack("<BBHIIff", bINFO)
    return (bpp, flags, w, h, scale, offset)


def usable(info):
    """True for a raster sea_floor can read: 16 bit signed integers,
    post-centric, in metres (scale 1, offset 0)."""
    if info is None:
        return False
    (bpp, flags, w, h, scale, offset) = info
    return (bpp == 2 and flags & 3 == 1 and flags & 4 and w > 1 and h > 1
            and math.isclose(scale, 1.0) and offset == 0)
