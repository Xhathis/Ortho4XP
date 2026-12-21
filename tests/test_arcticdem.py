"""ArcticDEM as an elevation source (#172).

The 1" Viewfinder HGTs north of 60 N are 1.7-7.7 m (land RMSE) from
ArcticDEM where a perfect 1" grid would be 0.7-1.4 m, and the Greenland
ones are shifted 11-19 m. The new source builds a per-tile GeoTIFF from
the ArcticDEM mosaic (heights moved to the geoid, gaps from the HGT), or
falls back to Viewfinder where ArcticDEM has no data.
"""
import math
import os

import numpy
from osgeo import gdal, osr
import pytest

import O4_ArcticDEM as ARCTIC
import O4_DEM_Utils as DEM
import O4_File_Names as FNAMES

gdal.UseExceptions()
LAT, LON = 64, -52
LONG_NAME = DEM.available_sources[DEM.available_sources.index("ArcticDEM") + 1]


def write_tif(path, array, geo, epsg, nodata):
    ds = gdal.GetDriverByName("GTiff").Create(
        str(path), array.shape[1], array.shape[0], 1, gdal.GDT_Float32)
    ds.SetGeoTransform(geo)
    srs = osr.SpatialReference()
    srs.ImportFromEPSG(epsg)
    ds.SetProjection(srs.ExportToWkt())
    ds.GetRasterBand(1).SetNoDataValue(nodata)
    ds.GetRasterBand(1).WriteArray(array)
    ds = None


@pytest.fixture
def world(tmp_path, monkeypatch):
    """A polar stereographic 'mosaic' (EPSG:3413, 500 m) over the west
    half of the tile at 130 m above the ellipsoid, nodata east of it; a
    constant geoid of 30 m; an HGT of 50 m."""
    monkeypatch.setattr(FNAMES, "Elevation_dir", str(tmp_path / "Elevation_data"))
    # the west half of the tile, in EPSG:3413
    t = osr.CoordinateTransformation(
        _srs(4326), _srs(3413))
    pts = [t.TransformPoint(la, lo) for la in (LAT - 0.2, LAT + 1.2)
           for lo in (LON - 0.2, LON + 0.5)]
    (x0, x1) = (min(p[0] for p in pts), max(p[0] for p in pts))
    (y0, y1) = (min(p[1] for p in pts), max(p[1] for p in pts))
    nx, ny = int((x1 - x0) / 500) + 1, int((y1 - y0) / 500) + 1
    a = numpy.full((ny, nx), 130.0, dtype=numpy.float32)
    mosaic = tmp_path / "mosaic.tif"
    write_tif(mosaic, a, (x0, 500, 0, y1, 0, -500), 3413, -9999)
    # cut what lies east of LON + 0.5 (the mosaic is a rectangle in 3413)
    ds = gdal.Open(str(mosaic), gdal.GA_Update)
    gt = ds.GetGeoTransform()
    back = osr.CoordinateTransformation(_srs(3413), _srs(4326))
    arr = ds.GetRasterBand(1).ReadAsArray()
    for j in range(ny):
        for i in range(nx):
            (la, lo, _) = back.TransformPoint(gt[0] + (i + 0.5) * 500,
                                              gt[3] - (j + 0.5) * 500)
            if lo > LON + 0.5:
                arr[j, i] = -9999
    ds.GetRasterBand(1).WriteArray(arr)
    ds = None
    geoid = tmp_path / "geoid.tif"
    write_tif(geoid, numpy.full((60, 120), 30.0, dtype=numpy.float32),
              (-180, 3, 0, 90, 0, -3), 4326, -32768)
    hgt = FNAMES.elevation_data("View", LAT, LON)
    os.makedirs(os.path.dirname(hgt))
    numpy.full((3601, 3601), 50, dtype=">i2").tofile(hgt)
    searched = []

    def search(bounds, session):
        searched.append(bounds)
        return [str(mosaic)] if mosaic.exists() else []

    monkeypatch.setattr(ARCTIC, "_search", search)
    monkeypatch.setattr(ARCTIC, "_ensure_geoid", lambda session: str(geoid))
    return (mosaic, hgt, searched)


def _srs(epsg):
    s = osr.SpatialReference()
    s.ImportFromEPSG(epsg)
    s.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    return s if epsg != 4326 else _latlon(s)


def _latlon(s):
    s.SetAxisMappingStrategy(osr.OAMS_AUTHORITY_COMPLIANT)   # lat, lon
    return s


def test_tile_grid():
    assert ARCTIC.tile_grid(64) == (1 + round(7200 * math.cos(math.radians(64.5))), 7201)
    assert ARCTIC.tile_grid(80)[0] < ARCTIC.tile_grid(60)[0]


def test_source_listed():
    assert "ArcticDEM" in DEM.available_sources[0::2]
    assert LONG_NAME.startswith("ArcticDEM")
    assert "ArcticDEM" not in DEM.global_sources
    assert FNAMES.elevation_data("ArcticDEM", LAT, LON).endswith(
        "N64W052_ArcticDEM.tif")


def test_make_tile(world):
    (mosaic, hgt, searched) = world
    assert ARCTIC.make_tile(LAT, LON, hgt) == ARCTIC.OK
    ds = gdal.Open(ARCTIC.tile_file(LAT, LON))
    (nx, ny) = ARCTIC.tile_grid(LAT)
    assert (ds.RasterXSize, ds.RasterYSize) == (nx, ny)
    gt = ds.GetGeoTransform()
    # pixel centres on the tile's edges
    assert gt[0] + gt[1] / 2 == pytest.approx(LON)
    assert gt[3] + gt[5] / 2 == pytest.approx(LAT + 1)
    a = ds.ReadAsArray()
    west, east = a[:, : nx // 4], a[:, -nx // 4:]
    assert numpy.allclose(west, 100, atol=0.01)       # 130 - geoid 30
    assert numpy.allclose(east, 50)                   # the HGT
    assert not os.path.exists(FNAMES.temp_path_for(ARCTIC.tile_file(LAT, LON)))


def test_no_coverage_is_remembered(world, monkeypatch):
    (mosaic, hgt, searched) = world
    mosaic.unlink()
    assert ARCTIC.ensure(LAT, LON, hgt) == ARCTIC.NO_COVERAGE
    assert ARCTIC.ensure(LAT, LON, hgt) == ARCTIC.NO_COVERAGE
    assert len(searched) == 1 and not os.path.exists(ARCTIC.tile_file(LAT, LON))


def test_too_little_coverage(world, monkeypatch):
    (mosaic, hgt, searched) = world
    monkeypatch.setattr(ARCTIC, "MIN_COVERAGE", 0.9)
    assert ARCTIC.make_tile(LAT, LON, hgt) == ARCTIC.NO_COVERAGE


def test_ensure_reuses_the_file(world, monkeypatch):
    (mosaic, hgt, searched) = world
    assert ARCTIC.ensure(LAT, LON, hgt) == ARCTIC.OK
    assert ARCTIC.ensure(LAT, LON, hgt) == ARCTIC.OK
    assert len(searched) == 1


def test_info_only_never_downloads(world):
    (mosaic, hgt, searched) = world
    assert ARCTIC.ensure(LAT, LON, hgt, info_only=True) == ARCTIC.NO_COVERAGE
    assert not searched


def test_failure(world, monkeypatch):
    (mosaic, hgt, searched) = world

    def boom(bounds, session):
        raise RuntimeError("no network")
    monkeypatch.setattr(ARCTIC, "_search", boom)
    assert ARCTIC.make_tile(LAT, LON, hgt) == ARCTIC.FAILED
    assert not os.path.exists(ARCTIC.tile_file(LAT, LON))


def test_dem_reads_arcticdem(world):
    dem = DEM.DEM(LAT, LON, LONG_NAME)
    (nx, ny) = ARCTIC.tile_grid(LAT)
    assert dem.alt_dem.shape == (ny, nx)
    assert float(dem.alt_dem[ny // 2, 10]) == pytest.approx(100, abs=0.01)
    assert float(dem.alt_dem[ny // 2, -10]) == pytest.approx(50)


def test_dem_falls_back_to_viewfinder(world, monkeypatch):
    (mosaic, hgt, searched) = world
    mosaic.unlink()
    called = []

    def combined(source, lat, lon, info_only, margin=True):
        called.append(source)
        return (4326, 0, 0, 1, 1, -32768, 3601, 3601,
                numpy.full((3601, 3601), 7.0, dtype=numpy.float32))
    monkeypatch.setattr(DEM, "build_combined_raster", combined)
    dem = DEM.DEM(LAT, LON, LONG_NAME)
    assert called == ["View"] and float(dem.alt_dem.max()) == 7.0


def test_dem_failure_raises(world, monkeypatch):
    monkeypatch.setattr(ARCTIC, "make_tile", lambda *a, **k: ARCTIC.FAILED)
    with pytest.raises(DEM.DEMError):
        DEM.DEM(LAT, LON, LONG_NAME)
