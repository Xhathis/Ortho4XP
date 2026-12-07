"""A library elevation file wins over world_tiles.png's sea flag (#158).

world_tiles.png calls sea some tiles with land (Jan Mayen, Bjornoya, north
Greenland): their file in Elevation_data was never read and the tiles
were built flat at 0 m. No network: downloads are replaced by a fake that
records calls; files are placeholders whose content read_elevation_from_file
(faked) serves.
"""
import os
import shutil

import numpy
import pytest

import O4_DEM_Utils as DEM
import O4_File_Names as FNAMES
import O4_UI_Utils as UI

B = DEM.COMBINED_MARGIN


@pytest.fixture
def lib(monkeypatch):
    """World of sea; grids[(lat, lon)] is the content of a library file,
    which exists only for the keys of grids."""
    shutil.rmtree(FNAMES.Elevation_dir, ignore_errors=True)
    monkeypatch.setattr(UI, "log", False)
    monkeypatch.setattr(
        DEM.Image, "open", lambda path: numpy.zeros((180, 360), numpy.uint8)
    )
    downloads = []
    monkeypatch.setattr(
        DEM, "ensure_elevation",
        lambda source, lat, lon, *a, **k: downloads.append((lat, lon)) or 0,
    )
    grids = {}

    def read(file_name, lat, lon, *a, **k):
        g = grids[(lat, lon)]
        return (4326, 0, 0, 1, 1, -32768, g.shape[1], g.shape[0], g)

    monkeypatch.setattr(DEM, "read_elevation_from_file", read)

    def put(lat, lon, grid):
        path = FNAMES.elevation_data("View", lat, lon)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        open(path, "wb").close()
        grids[(lat, lon)] = grid

    yield put, downloads
    shutil.rmtree(FNAMES.Elevation_dir, ignore_errors=True)


def _island(peak=533, west=2000):
    a = numpy.zeros((3601, 3601), numpy.float32)
    a[1000:1500, west:west + 600] = peak
    a[1200, 2300] = peak + 10
    return a


def test_sea_flag_but_land_in_file_uses_the_file(lib):
    # +74+019 Bjornoya: the island was 0 m in the DSF.
    (put, downloads) = lib
    a = _island()
    put(74, 19, a)
    alt = DEM.build_combined_raster("View", 74, 19, False)[-1]
    assert numpy.array_equal(alt[B:-B, B:-B], a)
    assert downloads == []  # sea tiles never download


def test_sea_flag_and_no_file_is_zero_without_download(lib):
    (put, downloads) = lib
    alt = DEM.build_combined_raster("View", 74, 19, False)[-1]
    assert not alt.any()
    assert downloads == []


@pytest.mark.parametrize("value", [0, 6128, -29])
def test_sea_flag_and_file_without_relief_stays_sea(lib, value):
    # Library files with one value in every post exist (6128 m near the
    # Bering Strait, -29 m in the Caspian): no terrain in them.
    (put, _) = lib
    put(61, -168, numpy.full((3601, 3601), value, numpy.float32))
    alt = DEM.build_combined_raster("View", 61, -168, False)[-1]
    assert not alt.any()


def test_neighbour_with_sea_flag_gives_its_margin(lib):
    # +74+018's east margin comes from N74E019, which world_tiles calls
    # sea: it was a strip of 0 m along the shared edge.
    (put, _) = lib
    a = _island(west=0)  # land up to the shared edge
    put(74, 18, numpy.zeros((3601, 3601), numpy.float32))
    put(74, 19, a)
    alt = DEM.build_combined_raster("View", 74, 18, False)[-1]
    assert alt[B:-B, -B:].any()
    assert numpy.array_equal(alt[B:-B, -B:], a[:, 1:B + 1])


def test_has_relief():
    assert DEM.has_relief(numpy.array([0, 0, 5], numpy.float32))
    assert not DEM.has_relief(numpy.zeros(9, numpy.float32))
    assert not DEM.has_relief(numpy.full(9, 6128, numpy.float32))
    assert not DEM.has_relief(numpy.array([-32768, 7, 7], numpy.float32))
    assert not DEM.has_relief(numpy.full(4, -32768, numpy.float32))
