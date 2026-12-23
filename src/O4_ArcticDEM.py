"""ArcticDEM as an elevation source (#172).

ArcticDEM v4.1 (Polar Geospatial Center, University of Minnesota) is a 2 m
to 32 m surface model of everything north of 60 N (and Alaska, Kamchatka)
made from stereo satellite imagery, free and openly licensed, served as
cloud-optimised GeoTIFFs: only the blocks a tile needs are read.

Measured 2026-12-08 against the 1" Viewfinder HGTs (land RMSE): Isafjordur
1.7 m, Ilulissat 2.2, Nuuk 5.0, Narsarsuaq 7.0, Sisimiut 7.0, Sogndal 7.7
(a perfect 1" grid would be 0.7-1.4). All four Greenland HGTs are
shifted 11-19 m. A Nuuk mesh built from it: 2.2 m vs 5.3 m.

Per tile, made once and kept as Elevation_data/<block>/<tile>_ArcticDEM.tif:
- the 10 m mosaic averaged into a grid of 0.5" north-south and about the
  same metres east-west, pixel centres on the tile's edges (so that
  neighbour tiles share their edge samples);
- heights above the EGM96 geoid like the HGTs (ArcticDEM is above the
  WGS84 ellipsoid; the geoid is PROJ's us_nga_egm96_15.tif, 2.5 MB,
  downloaded once into Elevation_data/geoid);
- where ArcticDEM has no data, the tile's Viewfinder HGT.

It is a surface model: forest canopy and buildings are in it (south of
the tree line a bare-earth model is better), and glaciers are as they
were in 2010-2018.
"""
import math
import os

import numpy
import requests

import O4_File_Names as FNAMES
import O4_UI_Utils as UI

try:
    from osgeo import gdal, osr
    gdal.UseExceptions()
    has_gdal = True
except ImportError:
    has_gdal = False

STAC_SEARCH = "https://stac.pgc.umn.edu/api/v1/search"
COLLECTION = "arcticdem-mosaics-v4.1-10m"
GEOID_URL = "https://cdn.proj.org/us_nga_egm96_15.tif"
NODATA = -32768.0
# ensure() results
OK, NO_COVERAGE, FAILED = "ok", "no coverage", "failed"
# Below this share of the tile's samples ArcticDEM is not worth it: the
# tile is at the edge of its coverage, the HGT is used whole.
MIN_COVERAGE = 0.02



def _session():
    """A requests session that says who asks (O4_Version.user_agent)."""
    from O4_Version import user_agent
    s = requests.Session()
    s.headers["User-Agent"] = user_agent
    return s

def tile_file(lat, lon):
    return FNAMES.base_file_name(lat, lon) + "_ArcticDEM.tif"


def geoid_file():
    return os.path.join(FNAMES.Elevation_dir, "geoid", "us_nga_egm96_15.tif")


def tile_grid(lat):
    """(nx, ny): samples of a tile's grid, centres on its edges; 0.5"
    north-south and the nearest whole number east-west for the same
    metres at the tile's middle latitude."""
    ny = 7201
    nx = 1 + max(1, round(7200 * math.cos(math.radians(lat + 0.5))))
    return (nx, ny)


def _bounds(lat, lon, nx, ny):
    (dx, dy) = (1 / (nx - 1), 1 / (ny - 1))
    return (lon - dx / 2, lat - dy / 2, lon + 1 + dx / 2, lat + 1 + dy / 2)


def _search(bounds, session):
    """The mosaic tiles' DEM URLs that cover bounds."""
    r = session.get(STAC_SEARCH, timeout=60, params={
        "collections": COLLECTION, "limit": 100,
        "bbox": ",".join("{:.6f}".format(b) for b in bounds)})
    r.raise_for_status()
    return [f["assets"]["dem"]["href"] for f in r.json()["features"]]


def _ensure_geoid(session):
    path = geoid_file()
    if os.path.isfile(path):
        return path
    UI.vprint(1, "    Downloading the EGM96 geoid grid from", GEOID_URL)
    r = session.get(GEOID_URL, timeout=120)
    r.raise_for_status()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = FNAMES.temp_path_for(path)
    with open(tmp, "wb") as f:
        f.write(r.content)
    os.replace(tmp, path)
    return path


def _warp(src, bounds, nx, ny, alg, src_nodata=None):
    ds = gdal.Warp("", src, format="MEM", dstSRS="EPSG:4326",
                   outputBounds=bounds, width=nx, height=ny,
                   resampleAlg=alg, srcNodata=src_nodata,
                   dstNodata=numpy.nan, outputType=gdal.GDT_Float32)
    return ds.GetRasterBand(1).ReadAsArray()


def make_tile(lat, lon, hgt_file, session=None):
    """Write the tile's ArcticDEM GeoTIFF. hgt_file: the HGT that fills
    ArcticDEM's gaps (None: they stay no_data). Returns OK, NO_COVERAGE
    or FAILED."""
    if not has_gdal:
        UI.lvprint(1, "    ERROR: ArcticDEM needs Gdal.")
        return FAILED
    session = session or _session()
    (nx, ny) = tile_grid(lat)
    bounds = _bounds(lat, lon, nx, ny)
    try:
        urls = _search(bounds, session)
        if not urls:
            return NO_COVERAGE
        UI.vprint(1, "    Reading ArcticDEM for tile",
                  FNAMES.short_latlon(lat, lon), "from", len(urls),
                  "mosaic tile(s).")
        gdal.SetConfigOption("GDAL_DISABLE_READDIR_ON_OPEN", "EMPTY_DIR")
        # (a local file stands for a URL in the tests)
        vrt = gdal.BuildVRT("", [u if os.path.isfile(u) else "/vsicurl/" + u
                                 for u in urls])
        alt = _warp(vrt, bounds, nx, ny, "average", -9999)
        vrt = None
        valid = numpy.isfinite(alt)
        if valid.mean() < MIN_COVERAGE:
            return NO_COVERAGE
        alt -= _warp(_ensure_geoid(session), bounds, nx, ny, "bilinear")
        if hgt_file and os.path.isfile(hgt_file) and not valid.all():
            fill = _warp(hgt_file, bounds, nx, ny, "bilinear", NODATA)
            alt[~valid] = fill[~valid]
        alt[~numpy.isfinite(alt)] = NODATA
        out = tile_file(lat, lon)
        os.makedirs(os.path.dirname(out), exist_ok=True)
        tmp = FNAMES.temp_path_for(out)
        drv = gdal.GetDriverByName("GTiff")
        ds = drv.Create(tmp, nx, ny, 1, gdal.GDT_Float32,
                        ["COMPRESS=DEFLATE", "PREDICTOR=3", "TILED=YES"])
        ds.SetGeoTransform((bounds[0], 1 / (nx - 1), 0, bounds[3], 0,
                            -1 / (ny - 1)))
        srs = osr.SpatialReference()
        srs.ImportFromEPSG(4326)
        ds.SetProjection(srs.ExportToWkt())
        band = ds.GetRasterBand(1)
        band.SetNoDataValue(NODATA)
        band.WriteArray(alt.astype(numpy.float32))
        ds = None
        # a neighbour's worker in a parallel batch may make this
        # tile's file at the same time, and read it (#239)
        FNAMES.finish_temp_file(tmp, out)
        if valid.all():
            UI.vprint(1, "    ArcticDEM covers all of tile",
                      FNAMES.short_latlon(lat, lon) + ".")
        else:
            UI.vprint(1, "    ArcticDEM: {:.1%} of tile {} covered, the rest "
                      "from {}.".format(valid.mean(),
                                        FNAMES.short_latlon(lat, lon),
                                        os.path.basename(hgt_file or "nothing")))
        return OK
    except (requests.RequestException, RuntimeError, OSError,
            ValueError, KeyError) as e:
        UI.lvprint(1, "    ERROR: ArcticDEM for tile",
                   FNAMES.short_latlon(lat, lon), "could not be made",
                   f"({type(e).__name__}: {e})")
        return FAILED


def ensure(lat, lon, hgt_file, info_only=False):
    """OK if the tile's ArcticDEM file is there (made now if needed),
    NO_COVERAGE where ArcticDEM has no data for it, FAILED otherwise.
    info_only never downloads: a missing file is NO_COVERAGE then."""
    if os.path.isfile(tile_file(lat, lon)):
        return OK
    if os.path.isfile(no_coverage_file(lat, lon)):
        return NO_COVERAGE
    if info_only:
        return NO_COVERAGE
    state = make_tile(lat, lon, hgt_file)
    if state == NO_COVERAGE:
        # remembered, so the search is not repeated at every step
        try:
            os.makedirs(os.path.dirname(no_coverage_file(lat, lon)),
                        exist_ok=True)
            with open(no_coverage_file(lat, lon), "w") as f:
                f.write("ArcticDEM has no data for this tile\n")
            # #270: the marker is for good (only its deletion asks
            # again); logged, so a chunk's check sees a new one, which a
            # service answering nothing for a while could have written
            # (review 2026-12-23, main 5)
            UI.lvprint(0, "   NOTE: no-coverage marker written:",
                       no_coverage_file(lat, lon), "-", "ArcticDEM has no data for this tile.")
        except OSError:
            pass
    return state


def no_coverage_file(lat, lon):
    return FNAMES.base_file_name(lat, lon) + "_ArcticDEM.none"
