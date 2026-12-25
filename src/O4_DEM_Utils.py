import os
import io
import copy
import types
import time
import requests
import zipfile
import itertools
from math import sqrt
import array
import numpy

try:
    from osgeo import gdal
    has_gdal = True
    gdal.UseExceptions()
except ImportError:
    has_gdal = False
from PIL import Image
from shapely import geometry
import O4_UI_Utils as UI
import O4_File_Names as FNAMES
import O4_ArcticDEM as ARCTIC
import O4_Best_DEM as BEST
from O4_Version import user_agent

available_sources = (
    "View",
    "Viewfinderpanoramas (J. de Ferranti) - mostly worldwide",
    "SRTM",
    "SRTMv3 (from OpenTopography) - NOW REQUIRES MANUAL DOWNLOAD",
    "NED1",
    'NED 1" (from USGS) - USA, Canada, Mexico',
    "NED1/3",
    'NED 1/3" (from USGS) - USA',
    "ALOS",
    "ALOS 3W30 (from OpenTopography) - NOW REQUIRES MANUAL DOWNLOAD",
    "ArcticDEM",
    "ArcticDEM 10 m (PGC) - north of 60 N, Viewfinderpanoramas elsewhere",
    "Best",
    "Best per tile - lidar/IFSAR terrain (Norway, USA), ArcticDEM "
    "(Greenland, Iceland), Viewfinderpanoramas elsewhere",
)

global_sources = ("View", "SRTM", "ALOS")

################################################################################
class DEMError(Exception):
    """The tile's own elevation data could not be read or downloaded.

    Used to be replaced silently with zero altitude, so a batch reported a
    flat tile as built.
    """


class NeighbourDEMError(DEMError):
    """A neighbour's elevation that this tile's step 1 needs (the shared
    edge line, #239; lakes across the border, #233) could not be read:
    building on with the tile's own data would leave a step at the border
    the neighbour does not have (review 2026-12-23, finding 4). The tile
    fails, to be built again when the data service answers (#245)."""


def _need_hgt_for(lat, lon, hgt, model, name):
    """The Viewfinder HGT fills a model's gaps when its tile file is made
    (ArcticDEM, Best): made without it, the gaps stayed no data, 0 m pits
    in the file kept for good (review 2026-12-23, finding 11). DEMError
    when the file is to be made and the HGT could not be downloaded,
    unless Viewfinder has no land there (#247)."""
    if os.path.isfile(hgt) or viewfinder_no_land(lat, lon):
        return
    f = model.tile_file(lat, lon)
    rules = getattr(model, "file_rules", None)
    if os.path.isfile(f) and (
            rules is None or rules(f) >= getattr(model, "BEST_RULES", 0)):
        return  # made already: the HGT is not needed
    raise DEMError(
        f"the Viewfinder elevation that fills {name}'s gaps could not be"
        " downloaded for this tile"
    )


################################################################################
class DEM:
    def __init__(
        self, lat, lon, source="", fill_nodata=True, info_only=False,
        partial_ok=False, margin=True, neighbours=None,
    ):
        """neighbours(lat, lon) -> (custom_dem, fill_nodata) of a
        neighbour tile, or None: given for a tile's own elevation, its
        edges are then shared with its neighbours' (#239)."""
        self.lat = lat
        self.lon = lon
        source = source.replace("{latlon}", FNAMES.hem_latlon(lat, lon))
        if ";" in source:
            self.alt = self.alt_composite
            self.alt_vec = self.alt_vec_composite
        else:
            self.alt = self.alt_nostrict
            self.alt_vec = self.alt_vec_nostrict
        self.load_data(source, info_only, partial_ok, margin)
        if info_only:
            return
        if neighbours is not None and ";" not in source:
            # before the fill: a void on the edge takes the neighbour's
            # data, and both tiles compare the same raw lines
            self.share_edges(neighbours)
        if fill_nodata == "to zero":
            self.nodata_to_zero()
        elif fill_nodata:
            if not fill_nodata_values_with_nearest_neighbor(
                self.alt_dem, self.nodata,
                "tile " + FNAMES.short_latlon(lat, lon), self.margin,
            ):
                UI.vprint(
                    1,
                    "   INFO: Dataset contains too much no_data to be filled.",
                )
                self.nodata_to_zero()

        UI.vprint(
            1,
            "    * Min altitude:",
            self.alt_dem.min(),
            ", Max altitude:",
            self.alt_dem.max(),
            ", Mean:",
            self.alt_dem.mean(),
        )

    def load_data(self, source, info_only=False, partial_ok=False,
                  margin=True):
        # Samples taken from neighbour tiles on each side of alt_dem.
        self.margin = 0
        if not source:
            if os.path.exists(FNAMES.generic_tif(self.lat, self.lon)):
                source = FNAMES.generic_tif(self.lat, self.lon)
            else:
                source = available_sources[1]
        if ";" in source:
            source, local_sources = source.split(";")[0], source.split(";")[1:]
        else:
            local_sources = None
        if source == available_sources[available_sources.index("ArcticDEM") + 1]:
            source = self.arcticdem_or_view(info_only)
        elif source == available_sources[available_sources.index("Best") + 1]:
            source = self.best_or_view(info_only)
        if source in available_sources[1::2]:
            short_source = available_sources[
                available_sources.index(source) - 1
            ]
            if short_source in global_sources:
                (
                    self.epsg,
                    self.x0,
                    self.y0,
                    self.x1,
                    self.y1,
                    self.nodata,
                    self.nxdem,
                    self.nydem,
                    self.alt_dem,
                ) = build_combined_raster(
                    short_source, self.lat, self.lon, info_only, margin
                )
                self.margin = COMBINED_MARGIN if margin else 0
            else:
                if ensure_elevation(short_source, self.lat, self.lon):
                    (
                        self.epsg,
                        self.x0,
                        self.y0,
                        self.x1,
                        self.y1,
                        self.nodata,
                        self.nxdem,
                        self.nydem,
                        self.alt_dem,
                    ) = read_elevation_from_file(
                        FNAMES.elevation_data(short_source, self.lat, self.lon),
                        self.lat,
                        self.lon,
                        info_only,
                        3601,
                    )
                else:
                    if not info_only:
                        raise DEMError(
                            f"could not get the {short_source} elevation file "
                            f"for this tile ({source})"
                        )
                    (
                        self.epsg,
                        self.x0,
                        self.y0,
                        self.x1,
                        self.y1,
                        self.nodata,
                        self.nxdem,
                        self.nydem,
                        self.alt_dem,
                    ) = (
                        4326,
                        0,
                        0,
                        1,
                        1,
                        -32768,
                        3601,
                        3601,
                        numpy.zeros((3601, 3601), dtype=numpy.float32),
                    )
        else:
            file_name = source
            (
                self.epsg,
                self.x0,
                self.y0,
                self.x1,
                self.y1,
                self.nodata,
                self.nxdem,
                self.nydem,
                self.alt_dem,
            ) = read_elevation_from_file(
                file_name, self.lat, self.lon, info_only
            )
            # A gap in the tile's main raster is filled by clamping (here
            # and in Triangle4XP): the raster's edge values are stretched
            # over the rest of the tile, which used to go unmentioned. A
            # composite's local sources and iterate's LIDAR cover part of
            # the tile by design (partial_ok).
            if not info_only and not partial_ok:
                gaps = raster_gaps_in_tile(
                    self.x0, self.y0, self.x1, self.y1, self.nxdem, self.nydem
                )
                if gaps:
                    UI.lvprint(
                        0,
                        "    WARNING: elevation raster", file_name,
                        "does not cover tile",
                        FNAMES.short_latlon(self.lat, self.lon),
                        "(missing: " + ", ".join(gaps) + "): its edge",
                        "values are extended there. Use a raster covering",
                        "the whole tile.",
                    )
        # The spacing of the tile's own data: a 3" HGT is upsampled to 1"
        # when read, which adds no detail. What a runway fit can resolve
        # (#166).
        self.step_deg = (self.x1 - self.x0) / max(self.nxdem - 1, 1)
        own = (
            FNAMES.elevation_data(short_source, self.lat, self.lon)
            if source in available_sources[1::2] else source
        )
        if hgt_samples(own) == 1201:
            self.step_deg = 1 / 1200
        if not local_sources:
            return
        self.subdems = tuple()
        for local_source in local_sources:
            self.subdems += (
                DEM(
                    self.lat, self.lon, local_source, False, info_only,
                    partial_ok=True,
                ),
            )
            self.subdems[-1].alt = self.subdems[-1].alt_strict
            self.subdems[-1].alt_vec = self.subdems[-1].alt_vec_strict

    def arcticdem_or_view(self, info_only):
        """The source to read for ArcticDEM (#172): its tile file, made
        now if needed (the Viewfinder HGT fills its gaps), or Viewfinder
        where ArcticDEM has no data."""
        view = available_sources[1]
        hgt = FNAMES.elevation_data("View", self.lat, self.lon)
        if not info_only and not os.path.isfile(hgt):
            if not ensure_elevation("View", self.lat, self.lon):
                _need_hgt_for(self.lat, self.lon, hgt, ARCTIC, "ArcticDEM")
        state = ARCTIC.ensure(self.lat, self.lon, hgt, info_only)
        if state == ARCTIC.OK:
            return ARCTIC.tile_file(self.lat, self.lon)
        if state == ARCTIC.NO_COVERAGE:
            if not info_only:
                UI.vprint(1, "    ArcticDEM has no data for tile",
                          FNAMES.short_latlon(self.lat, self.lon) + ":",
                          "Viewfinderpanoramas used.")
            return view
        if info_only:
            return view
        raise DEMError("ArcticDEM could not be read for this tile")

    def best_or_view(self, info_only):
        """The source to read for Best (#186): its tile file, made now if
        needed, or Viewfinder where no better model has data."""
        view = available_sources[1]
        hgt = FNAMES.elevation_data("View", self.lat, self.lon)
        if not info_only and not os.path.isfile(hgt):
            if not ensure_elevation("View", self.lat, self.lon):
                _need_hgt_for(self.lat, self.lon, hgt, BEST, "the Best terrain")
        state = BEST.ensure(self.lat, self.lon, hgt, info_only)
        if state == BEST.OK:
            return BEST.tile_file(self.lat, self.lon)
        if state == BEST.NO_COVERAGE:
            if not info_only:
                UI.vprint(1, "    No better terrain model than",
                          "Viewfinderpanoramas for tile",
                          FNAMES.short_latlon(self.lat, self.lon) + ".")
            return view
        if info_only:
            return view
        raise DEMError("the Best terrain could not be made for this tile")

    def share_edges(self, neighbours):
        """harmonise_edges with the raw elevation of the neighbours that
        have land (a sea neighbour, or one that cannot be read, is left
        out: its tile is not built)."""
        loaded = {}

        def neighbour(i, j):
            if (i, j) not in loaded:
                (lat, lon) = (self.lat + j, self.lon + i)
                dem = None
                setting = None
                if -90 <= lat < 90 and -180 <= lon < 180:
                    setting = neighbours(lat, lon)
                if setting is not None:
                    try:
                        dem = DEM(lat, lon, setting[0], fill_nodata=False,
                                  margin=False)
                        if not has_relief(dem.alt_dem, dem.nodata):
                            dem = None  # sea: no tile is built there
                    except (DEMError, OSError, ValueError, RuntimeError) as e:
                        # the neighbour has a tile config: it is built,
                        # and needs its data too (#245)
                        raise NeighbourDEMError(
                            "the elevation of neighbour tile "
                            f"{FNAMES.short_latlon(lat, lon)} could not be "
                            f"read ({e}): the shared edge would differ"
                        ) from e
                loaded[(i, j)] = dem
            return loaded[(i, j)]

        UI.vprint(1, "    Sharing the tile's edges with its neighbours.")
        changed = harmonise_edges(self, neighbour)
        if changed:
            UI.vprint(1, f"    {changed} edge(s) differed from the"
                      " neighbour's by more than", EDGE_TOL, "m somewhere:"
                      " blended into the shared line.")

    def snapshot(self):
        """A copy of the elevation as it is now, to read with alt and
        alt_vec: later changes to alt_dem (the airport smoothing, the ramps)
        do not reach it."""
        snap = copy.copy(self)
        snap.alt_dem = numpy.array(self.alt_dem)
        # __init__ bound alt and alt_vec to self: a plain copy would still
        # read self's array
        for name in ("alt", "alt_vec"):
            setattr(snap, name,
                    types.MethodType(getattr(self, name).__func__, snap))
        return snap

    def nodata_to_zero(self):
        if (self.alt_dem == self.nodata).any():
            UI.vprint(1, "   INFO: Replacing nodata nodes with zero altitude.")
            self.alt_dem[self.alt_dem == self.nodata] = 0
        self.nodata = -32768
        return

    def write_to_file(self, filename):
        self.alt_dem.astype(numpy.float32).tofile(filename)
        return


    def super_level_set(self, level, wgs84_bbox):
        (lonmin, lonmax, latmin, latmax) = wgs84_bbox
        xmin = lonmin - self.lon
        xmax = lonmax - self.lon
        ymin = latmin - self.lat
        ymax = latmax - self.lat
        if xmin < self.x0:
            xmin = self.x0
        if xmax > self.x1:
            xmax = self.x1
        if ymin < self.y0:
            ymin = self.y0
        if ymax > self.y1:
            ymax = self.y1
        pixx0 = round((xmin - self.x0) / (self.x1 - self.x0) * (self.nxdem - 1))
        pixx1 = round((xmax - self.x0) / (self.x1 - self.x0) * (self.nxdem - 1))
        pixy0 = round((self.y1 - ymax) / (self.y1 - self.y0) * (self.nydem - 1))
        pixy1 = round((self.y1 - ymin) / (self.y1 - self.y0) * (self.nydem - 1))
        return (
            (
                xmin + self.lon,
                xmax + self.lon,
                ymin + self.lat,
                ymax + self.lat,
            ),
            self.alt_dem[pixy0 : pixy1 + 1, pixx0 : pixx1 + 1] >= level,
        )

    def alt_nostrict(self, node):
        Nx = self.nxdem - 1
        Ny = self.nydem - 1
        x = node[0]
        y = node[1]
        x = max(x, self.x0)
        x = min(x, self.x1)
        y = max(y, self.y0)
        y = min(y, self.y1)
        px = (x - self.x0) / (self.x1 - self.x0) * Nx
        py = (y - self.y0) / (self.y1 - self.y0) * Ny
        nx = int(px)
        Nminusny = Ny - int(py)
        rx = px - nx
        ry = py + Nminusny - Ny
        t1 = self.alt_dem[Nminusny, nx]
        t2 = self.alt_dem[
            (Nminusny - 1) * (Nminusny >= 1),
            (nx + 1) * (nx < Nx) + Nx * (nx == Nx),
        ]
        t3 = self.alt_dem[Nminusny, (nx + 1) * (nx < Nx) + Nx * (nx == Nx)]
        t4 = self.alt_dem[(Nminusny - 1) * (Nminusny >= 1), nx]
        return ((1 - rx) * t1 + ry * t2 + (rx - ry) * t3) * (rx >= ry) + (
            (1 - ry) * t1 + rx * t2 + (ry - rx) * t4
        ) * (rx < ry)

    def alt_strict(self, node):
        x = node[0]
        y = node[1]
        return (
            self.nodata
            if (
                (x > self.x1) or (x < self.x0) or (y < self.y0) or (y > self.y1)
            )
            else self.alt_dem[
                int(
                    round(
                        (self.y1 - y) / (self.y1 - self.y0) * (self.nydem - 1)
                    )
                ),
                int(
                    round(
                        (x - self.x0) / (self.x1 - self.x0) * (self.nxdem - 1)
                    )
                ),
            ]
        )

    def alt_composite(self, node):
        for subdem in self.subdems[::-1]:
            tmp = subdem.alt_strict(node)
            if tmp != subdem.nodata:
                return tmp
        return self.alt_nostrict(node)

    def alt_vec_nostrict(self, way):
        Nx = self.nxdem - 1
        Ny = self.nydem - 1
        x, y = way[:, 0], way[:, 1]
        x = numpy.maximum.reduce([x, self.x0 * numpy.ones(x.shape)])
        x = numpy.minimum.reduce([x, self.x1 * numpy.ones(x.shape)])
        y = numpy.maximum.reduce([y, self.y0 * numpy.ones(y.shape)])
        y = numpy.minimum.reduce([y, self.y1 * numpy.ones(y.shape)])
        px = (x - self.x0) / (self.x1 - self.x0) * Nx
        py = (y - self.y0) / (self.y1 - self.y0) * Ny
        nx = px.astype(numpy.uint16)
        Nminusny = Ny - py.astype(numpy.uint16)
        rx = px - nx
        ry = py + Nminusny - Ny
        # Fancy indexing picks the same float32 samples as the former
        # per-point list comprehensions (alt_dem[i][j]), ~7x faster; this
        # runs for every node of every way in steps 1 and 3.
        up = (Nminusny - 1) * (Nminusny >= 1)
        right = (nx + 1) * (nx < Nx) + Nx * (nx == Nx)
        t1 = self.alt_dem[Nminusny, nx]
        t2 = self.alt_dem[up, right]
        t3 = self.alt_dem[Nminusny, right]
        t4 = self.alt_dem[up, nx]
        return ((1 - rx) * t1 + ry * t2 + (rx - ry) * t3) * (rx >= ry) + (
            (1 - ry) * t1 + rx * t2 + (ry - rx) * t4
        ) * (rx < ry)

    def alt_vec_strict(self, way):
        x, y = way[:, 0], way[:, 1]
        mask = (x >= self.x0) * (x <= self.x1) * (y >= self.y0) * (y <= self.y1)
        nx = numpy.round(
            (x - self.x0) / (self.x1 - self.x0) * (self.nxdem - 1)
        ).astype(numpy.uint16)
        Nminusny = numpy.round(
            (self.y1 - y) / (self.y1 - self.y0) * (self.nydem - 1)
        ).astype(numpy.uint16)
        return numpy.array(
            [
                self.alt_dem[i][j] if k else self.nodata
                for i, j, k in zip(Nminusny, nx, mask)
            ]
        )

    def alt_vec_composite(self, way):
        tmp = self.alt_vec_nostrict(way)
        for subdem in self.subdems:
            tmp2 = subdem.alt_vec_strict(way)
            tmp[tmp2 != subdem.nodata] = tmp2[tmp2 != subdem.nodata]
        return tmp

################################################################################
# Samples (0.01 degree) taken from each neighbour tile around the tile.
COMBINED_MARGIN = 36


class AreaAltitudes:
    """Altitudes over a tile and its eight neighbours, read with
    tile-relative coordinates like DEM.alt_vec.

    A lake crossing the tile border used to get its level from the part
    inside each tile: at +66+015 the strip of a reservoir east of 15 E was
    its bare low-water bottom and was left to smoothing, 5-14 m above the
    547 m the rest got in +66+014, a wall along the border (#233). Both
    tiles see the whole lake polygon in their OSM data: sampled on both
    tiles' elevation, it gets the same level in each. The neighbours'
    elevation is loaded at first need with source_of(lat, lon) ->
    (custom_dem, fill_nodata); NaN where it cannot be read or beyond the
    3x3 tiles.

    own_source, the tile's own (custom_dem, fill_nodata): its elevation is
    then read again from its file, as the neighbours read it, and tile_dem
    is not used. tile_dem's edges are blended with the neighbours' (#239)
    and it holds the airport ramps, while a neighbour's file is read as it
    is: each tile judged a border lake on its own blended half and the
    other's raw one, and a lake flat in one tile was not in the other (#281:
    36 m apart at -48-075/-48-074).
    """

    def __init__(self, tile_dem, lat, lon, source_of, required=None,
                 own_source=None):
        self.lat = lat
        self.lon = lon
        self.source_of = source_of
        # required(lat, lon): the neighbour is built (has a tile config);
        # its elevation must then be read (#245)
        self.required = required
        self.own_source = own_source
        self.dems = {} if own_source is not None else {(0, 0): tile_dem}

    def dem(self, i, j):
        if (i, j) == (0, 0) and (0, 0) not in self.dems:
            (source, fill_nodata) = self.own_source
            UI.vprint(1, "      The tile's own elevation, as its neighbours",
                      "read it, for the lakes at the border:")
            try:
                self.dems[(0, 0)] = DEM(self.lat, self.lon, source,
                                        fill_nodata, margin=False)
            except (OSError, ValueError, RuntimeError) as e:
                raise DEMError("the tile's own elevation could not be read "
                               f"again ({e})") from e
        if (i, j) not in self.dems:
            (lat, lon) = (self.lat + j, self.lon + i)
            dem = None
            setting = None
            if -90 <= lat < 90 and -180 <= lon < 180:
                setting = self.source_of(lat, lon)
            if setting is not None:
                (source, fill_nodata) = setting
                UI.vprint(1, "      Elevation of the neighbour tile",
                          FNAMES.short_latlon(lat, lon),
                          "for the lakes crossing the border:")
                try:
                    dem = DEM(lat, lon, source, fill_nodata, margin=False)
                except (DEMError, OSError, ValueError, RuntimeError) as e:
                    if self.required and self.required(lat, lon):
                        raise NeighbourDEMError(
                            "the elevation of neighbour tile "
                            f"{FNAMES.short_latlon(lat, lon)} could not be "
                            f"read ({e}): a lake across the border would "
                            "get another level"
                        ) from e
                    UI.lvprint(1, "      NOTE: it could not be read",
                               f"({e}): those lakes are levelled from",
                               "this tile's part.")
            self.dems[(i, j)] = dem
        return self.dems[(i, j)]

    def dems_over(self, area):
        """The elevation of every tile (of the 3 x 3) that area (a shapely
        geometry, tile-relative) reaches, None left out. The polygon
        itself is tested, not its bounding box: an L-shaped or diagonal
        lake would load a corner tile it never touches, and since #245 an
        unreadable built neighbour fails step 1 (review 2026-12-23, R6)."""
        (xmin, ymin, xmax, ymax) = area.bounds
        out = []
        for a in range(max(-1, int(numpy.floor(xmin))),
                       min(1, int(numpy.floor(xmax))) + 1):
            for b in range(max(-1, int(numpy.floor(ymin))),
                           min(1, int(numpy.floor(ymax))) + 1):
                if (a, b) != (0, 0) and not area.intersects(
                        geometry.box(a, b, a + 1, b + 1)):
                    continue
                dem = self.dem(a, b)
                if dem is not None:
                    out.append(dem)
        return out

    @staticmethod
    def tile_of(points):
        """(i, j) arrays: the tile of each point, (0, 0) for this one; its
        own edges are its own."""
        points = numpy.asarray(points, dtype=numpy.float64).reshape(-1, 2)
        (x, y) = (points[:, 0], points[:, 1])
        i = numpy.where((x >= 0) & (x <= 1), 0, numpy.floor(x)).astype(int)
        j = numpy.where((y >= 0) & (y <= 1), 0, numpy.floor(y)).astype(int)
        return (i, j)

    def __call__(self, points):
        points = numpy.asarray(points, dtype=numpy.float64).reshape(-1, 2)
        (i, j) = self.tile_of(points)
        out = numpy.full(len(points), numpy.nan)
        for (a, b) in set(zip(i.tolist(), j.tolist())):
            if abs(a) > 1 or abs(b) > 1:
                continue
            dem = self.dem(a, b)
            if dem is None:
                continue
            sel = (i == a) & (j == b)
            shifted = points[sel] - (a, b)
            out[sel] = dem.alt_vec(shifted)
        return out


################################################################################
# Shared tile edges (#239). Each tile's elevation file holds the sample
# line on its border, and so does its neighbour's: the two were never
# compared. Where they differ the mesh steps at the border, as each tile's
# border vertices take its own file's line. The census of 2026-12-22 found
# 316 of 2,150 HGT pairs differing by more than 20 m somewhere, and corrupt
# edge lines in the source files: N49W119/N49W120's south row at 0 m (a
# 1,800 m trench along 49 N), N61W142..N63W142's east column at half its
# height, N35E137/N35E138/N36E137's line at two thirds; voids on an edge
# were filled by each tile from its own interior. Both tiles now compute
# the same line from the same four lines (each file's edge and the line
# next to it), and blend their own data into it.
EDGE_TOL = 5.0        # m; an edge sample this far beyond its inner lines
EDGE_TAPER_DEG = 0.01  # the blend's width (the combined raster's margin)


def shared_edge(ea, ia, ha, eb, ib, hb):
    return shared_edge_and_trust(ea, ia, ha, eb, ib, hb)[0]


def shared_edge_and_trust(ea, ia, ha, eb, ib, hb):
    """The shared edge line of two tiles, from each one's edge line (ea,
    eb), the line next to it inside (ia, ib, at distances ha, hb from the
    edge) and NaN where a file has no data. An edge sample is plausible
    within its two inner lines' range, widened by EDGE_TOL and a quarter
    of their difference (steep ground); a corrupt or void one is not. Both
    plausible: their mean; one: that one; none: the line interpolated
    between the inner lines. Symmetric: swapping a and b gives the same.
    Returns (line, a plausible, b plausible, tolerance)."""
    # rounded: the two tiles interpolate each other's lines, and a sample
    # at the tolerance's limit must be judged alike on both sides
    (ea, ia, eb, ib) = (numpy.round(numpy.asarray(v, dtype=numpy.float64), 3)
                        for v in (ea, ia, eb, ib))
    with numpy.errstate(invalid="ignore"):
        lo = numpy.fmin(ia, ib)
        hi = numpy.fmax(ia, ib)
        spread = numpy.where(numpy.isfinite(ia) & numpy.isfinite(ib),
                             numpy.abs(ia - ib), 0.0)
        t = EDGE_TOL + 0.25 * spread
        known = numpy.isfinite(lo)

        def plausible(e):
            return numpy.isfinite(e) & (~known | ((e >= lo - t)
                                                  & (e <= hi + t)))
        va = plausible(ea)
        vb = plausible(eb)
        m = numpy.where(
            numpy.isfinite(ia) & numpy.isfinite(ib),
            (ia * hb + ib * ha) / (ha + hb),
            numpy.where(numpy.isfinite(ia), ia, ib),
        )
    line = numpy.where(va & vb, 0.5 * (ea + eb),
                       numpy.where(va, ea, numpy.where(vb, eb, m)))
    return (line, va, vb, t)


def _nan(dem, a):
    a = numpy.array(a, dtype=numpy.float64)
    a[a == dem.nodata] = numpy.nan
    return a


def _grid_index(v0, v1, n, value):
    """Index of the sample at value on a grid of n samples from v0 to v1,
    None if none lies there (or no sample line next to it inside)."""
    if n < 3 or v1 <= v0:
        return None
    k = (value - v0) / (v1 - v0) * (n - 1)
    r = int(round(k))
    if abs(k - r) > 1e-3 or not (0 <= r <= n - 1):
        return None
    return r


def edge_lines(dem, side):
    """(positions, edge, inner, spacing, index, step) of dem's own tile
    on side W/E/S/N: positions along the edge (tile units, 0 to 1), the
    edge line and the line next to it inside (NaN for no data), their
    distance (tile units), the edge's row or column in alt_dem and the
    direction inward (+1/-1). None if the grid has no line on that edge.
    The inner line's two end samples are NaN: they lie on the edges
    across it (a corrupt line there must not judge this one's corner)."""
    lines = _edge_lines(dem, side)
    if lines is not None:
        inner = lines[2]
        if len(inner) > 2:
            inner[0] = inner[-1] = numpy.nan
    return lines


def _edge_lines(dem, side):
    (ny, nx) = dem.alt_dem.shape
    if side in ("W", "E"):
        c = _grid_index(dem.x0, dem.x1, nx, 0.0 if side == "W" else 1.0)
        if c is None:
            return None
        step = 1 if side == "W" else -1
        if not 0 <= c + step < nx:
            return None
        ys = dem.y1 - numpy.arange(ny) * (dem.y1 - dem.y0) / (ny - 1)
        inside = (ys >= -1e-9) & (ys <= 1 + 1e-9)
        return (ys[inside], _nan(dem, dem.alt_dem[inside, c]),
                _nan(dem, dem.alt_dem[inside, c + step]),
                (dem.x1 - dem.x0) / (nx - 1), c, step)
    r = _grid_index(dem.y0, dem.y1, ny, 0.0 if side == "S" else 1.0)
    if r is None:
        return None
    r = ny - 1 - r  # rows run from the north
    step = -1 if side == "S" else 1
    if not 0 <= r + step < ny:
        return None
    xs = dem.x0 + numpy.arange(nx) * (dem.x1 - dem.x0) / (nx - 1)
    inside = (xs >= -1e-9) & (xs <= 1 + 1e-9)
    return (xs[inside], _nan(dem, dem.alt_dem[r, inside]),
            _nan(dem, dem.alt_dem[r + step, inside]),
            (dem.y1 - dem.y0) / (ny - 1), r, step)


def _interp_nan(x, xp, fp):
    """fp (NaN for no data) at x, linear; NaN next to a no-data sample."""
    ok = numpy.isfinite(fp)
    if ok.sum() < 2:
        return numpy.full(len(x), numpy.nan)
    out = numpy.interp(x, xp[ok], fp[ok])
    bad = numpy.interp(x, xp, (~ok).astype(numpy.float64)) > 0
    out[bad] = numpy.nan
    return out


OPPOSITE = {"W": "E", "E": "W", "S": "N", "N": "S"}
NEIGHBOUR = {"W": (-1, 0), "E": (1, 0), "S": (0, -1), "N": (0, 1)}


def shared_line(da, side, db):
    """The shared line of da's side and db's opposite side (db the tile
    beyond it), at da's samples: (positions, line, da's edge, da's inner
    line, spacing, index, step, da's edge plausible, tolerance), or None
    if a grid has no line there."""
    own = edge_lines(da, side)
    theirs = edge_lines(db, OPPOSITE[side]) if db is not None else None
    if own is None or theirs is None:
        return None
    (pos, ea, ia, ha, idx, step) = own
    (pb, eb, ib, hb, _, _) = theirs
    o = numpy.argsort(pb)
    (pb, eb, ib) = (pb[o], eb[o], ib[o])
    # The line is worked out on the coarser of the two grids, the same
    # one for both tiles, and the finer one follows it: both edges are
    # then the same polyline (with a different number of samples per row,
    # as ArcticDEM's and Best's grids north and south of a border have,
    # each tile working on its own samples left steps of up to 15 m).
    o = numpy.argsort(pos)
    (pa_s, ea_s, ia_s) = (pos[o], ea[o], ia[o])
    if len(pb) < len(pa_s) or (len(pb) == len(pa_s)
                               and not numpy.allclose(pb, pa_s)
                               and pb[1] > pa_s[1]):
        common = pb
    else:
        common = pa_s
    ca = _resample(common, pa_s, ea_s, ia_s)
    cb = _resample(common, pb, eb, ib)
    (cl, cva, cvb, _) = shared_edge_and_trust(ca[0], ca[1], ha, cb[0], cb[1],
                                              hb)
    _line_ends(common, cl, cva, cvb, ca[0], cb[0])
    line = _interp_nan(pos, common, cl)
    # this tile's own samples, judged on its grid, for its blend
    (_, va, _, t) = shared_edge_and_trust(
        ea, ia, ha, _interp_nan(pos, pb, eb), _interp_nan(pos, pb, ib), hb)
    own_ok = numpy.interp(pos, common, cva.astype(numpy.float64)) > 0.5
    va = va & own_ok
    return (pos, line, ea, ia, ha, idx, step, va, t)


def _resample(at, pos, edge, inner):
    """A tile's edge and inner lines (sorted by pos) at positions at; the
    inner line's ends stay unknown there (edge_lines)."""
    if len(at) == len(pos) and numpy.allclose(at, pos):
        return (edge, inner)
    e = _interp_nan(at, pos, edge)
    i = _interp_nan(at, pos, inner)
    i[0] = i[-1] = numpy.nan
    return (e, i)


def _line_ends(pos, line, va, vb, ea, eb):
    """The line's two end samples, in place. Their inner lines are the
    lines across (edge_lines leaves them out), so they are judged by the
    shared line next to them instead: an end sample within EDGE_TOL plus
    the line's slope of its extension is plausible; none: the extension.
    At 141 W N61W142 and its neighbour N62W142 both had half heights at
    their common corner, and passed as plausible."""
    n = len(line)
    if n < 4:
        return
    order = numpy.argsort(pos)
    for (k, k1, k2) in ((order[0], order[1], order[2]),
                        (order[-1], order[-2], order[-3])):
        (s1, s2) = (line[k1], line[k2])
        if not (numpy.isfinite(s1) and numpy.isfinite(s2)):
            continue
        guess = round(float(2 * s1 - s2), 3)
        tol = EDGE_TOL + 2 * abs(float(s1 - s2))
        ok_a = bool(numpy.isfinite(ea[k]) and abs(ea[k] - guess) <= tol)
        ok_b = bool(numpy.isfinite(eb[k]) and abs(eb[k] - guess) <= tol)
        if ok_a and ok_b:
            line[k] = 0.5 * (ea[k] + eb[k])
        elif ok_a:
            line[k] = ea[k]
        elif ok_b:
            line[k] = eb[k]
        else:
            line[k] = guess
        va[k] = ok_a
        vb[k] = ok_b


def _line_end(line, at):
    """The shared line's value at position at (0 or 1), None if NaN."""
    (pos, s) = (line[0], line[1])
    k = int(numpy.argmin(numpy.abs(pos - at)))
    return float(s[k]) if numpy.isfinite(s[k]) else None


def harmonise_edges(dem, neighbour):
    """Make dem's tile edges the lines its neighbours compute too
    (shared_edge), and blend its own data into them over EDGE_TAPER_DEG.
    neighbour(i, j) is the raw (unfilled) DEM of the tile i east, j north,
    or None (no file, sea, the world's edge). Corners take the median of
    the median of the shared lines of the four tiles that meet there
    (each tile computes all four, from the same files). Returns the
    number of edges changed by more than EDGE_TOL somewhere."""
    lines = {}
    for side in ("W", "E", "S", "N"):
        sl = shared_line(dem, side, neighbour(*NEIGHBOUR[side]))
        if sl is None:
            continue
        (pos, s, ea, ia, ha, idx, step, va, t) = sl
        lines[side] = [pos, ea, ia, s, idx, step, ha, va, t]
    if not lines:
        return 0
    corner_of = {("W", "S"): (-1, -1, 0.0, 0.0), ("E", "S"): (1, -1, 1.0, 0.0),
                 ("W", "N"): (-1, 1, 0.0, 1.0), ("E", "N"): (1, 1, 1.0, 1.0)}
    for ((sx, sy), (i, j, x, y)) in corner_of.items():
        # the four lines meeting at the corner: this tile's two, and the
        # two between its neighbours there
        horiz = neighbour(i, 0)   # beyond side sx
        vert = neighbour(0, j)    # beyond side sy
        diag = neighbour(i, j)
        vals = []
        for (da, side, db, at) in (
                (dem, sx, horiz, y), (dem, sy, vert, x),
                (vert, sx, diag, 1.0 - y), (horiz, sy, diag, 1.0 - x)):
            if da is None or db is None:
                continue
            if da is dem:
                if side not in lines:
                    continue
                sl = (lines[side][0], lines[side][3])
            else:
                sl = shared_line(da, side, db)
                if sl is None:
                    continue
            v = _line_end(sl, at)
            if v is not None:
                vals.append(v)
        if len(vals) < 2:
            continue
        cv = float(numpy.median(vals))
        for (side, at) in ((sx, y), (sy, x)):
            if side not in lines:
                continue
            (pos, s) = (lines[side][0], lines[side][3])
            k = int(numpy.argmin(numpy.abs(pos - at)))
            ref = s[k]
            if not numpy.isfinite(ref):
                continue
            d = numpy.abs(pos - at)
            w = numpy.clip(1 - d / EDGE_TAPER_DEG, 0, 1)
            s = s + (cv - ref) * w
            s[k] = cv
            lines[side][3] = s
    changed = 0
    finals = []
    for (side, (pos, ea, ia, s, idx, step, ha, va, t)) in lines.items():
        ok = numpy.isfinite(s)
        if not ok.any():
            continue
        # The interior is blended toward the shared line where it differs:
        # measured from this tile's edge where that was plausible; from
        # the line inside where the edge was corrupt or void, and only
        # beyond the steep-ground tolerance (a corrupt line over a sound
        # interior is just replaced)
        with numpy.errstate(invalid="ignore"):
            base = numpy.where(va, ea, ia)
            # the ends have no inner sample of their own (edge_lines): the
            # blend there continues the one next to them along the line
            order = numpy.argsort(pos)
            for (k, k1) in ((order[0], order[1]), (order[-1], order[-2])):
                if not numpy.isfinite(base[k]) and numpy.isfinite(base[k1]):
                    base[k] = s[k] - (s[k1] - base[k1])
            delta = numpy.where(ok & numpy.isfinite(base), s - base, 0.0)
            far = numpy.where(va, numpy.abs(delta) > EDGE_TOL,
                              numpy.abs(delta) > t)
        if far.any():
            changed += 1
        k_max = max(1, int(round(EDGE_TAPER_DEG / ha)))
        # samples of alt_dem along the edge that lie in the tile
        if side in ("W", "E"):
            (ny, nx) = dem.alt_dem.shape
            ys = dem.y1 - numpy.arange(ny) * (dem.y1 - dem.y0) / (ny - 1)
            rows = numpy.nonzero((ys >= -1e-9) & (ys <= 1 + 1e-9))[0]
            finals.append(((rows[ok], idx), s[ok]))
            for d in range(1, k_max):
                c = idx + d * step
                if not 0 <= c < nx:
                    break
                w = 1 - d / k_max
                col = dem.alt_dem[rows, c]
                valid = far & (col != dem.nodata)
                col[valid] += (delta[valid] * w).astype(col.dtype)
                dem.alt_dem[rows, c] = col
        else:
            (ny, nx) = dem.alt_dem.shape
            xs = dem.x0 + numpy.arange(nx) * (dem.x1 - dem.x0) / (nx - 1)
            cols = numpy.nonzero((xs >= -1e-9) & (xs <= 1 + 1e-9))[0]
            finals.append(((idx, cols[ok]), s[ok]))
            for d in range(1, k_max):
                r = idx + d * step
                if not 0 <= r < ny:
                    break
                w = 1 - d / k_max
                row = dem.alt_dem[r, cols]
                valid = far & (row != dem.nodata)
                row[valid] += (delta[valid] * w).astype(row.dtype)
                dem.alt_dem[r, cols] = row
    for (where, values) in finals:
        dem.alt_dem[where] = values
    return changed



def thin_to_grid(alt_dem, base):
    """Every k-th sample of a grid k times finer than base, else None.

    For grids whose corner samples lie on the tile's edges (base 3601, 1"):
    a 0.5" file (7201 x 7201) or a 1/3" one (10801) holds every 1" post, so
    alt_dem[::k, ::k] is exactly the 1" grid of the same survey: nothing
    interpolated or shifted, only the finer detail dropped. The combined
    raster needs base x base; a custom_dem pointing at the file keeps its
    full resolution.
    """
    n = alt_dem.shape[0]
    if (
        alt_dem.shape != (n, n)
        or n <= base
        or (n - 1) % (base - 1)
    ):
        return None
    k = (n - 1) // (base - 1)
    return alt_dem[::k, ::k]


def build_combined_raster(source, lat, lon, info_only, margin=True):
    """The tile's raster of a global source, with COMBINED_MARGIN samples
    of its neighbours on each side; without margin, its own file alone
    (AreaAltitudes: a neighbour's neighbours are not needed, nor fetched).
    """
    world_tiles = numpy.array(
        Image.open(os.path.join(FNAMES.Utils_dir, "world_tiles.png"))
    )
    if source in ("View", "SRTM"):
        base = 3601
        overlap = 1
        beyond = COMBINED_MARGIN
        x0 = y0 = -0.01
        x1 = y1 = 1.01
        epsg = 4326
        nodata = -32768
        nxdem = nydem = base + 2 * beyond  # = 3673
        if not margin:
            (x0, y0, x1, y1, nxdem, nydem) = (0, 0, 1, 1, base, base)
    elif source == ("ALOS"):
        base = 3600
        overlap = 0
        beyond = COMBINED_MARGIN
        eps = 1 / 7200
        x0 = y0 = -0.01 + eps
        x1 = y1 = 1.01 - eps
        epsg = 4326
        nodata = -32768
        nxdem = nydem = base + 2 * beyond  # = 3672
        if not margin:
            (x0, y0, x1, y1) = (eps, eps, 1 - eps, 1 - eps)
            nxdem = nydem = base
    if info_only:
        return (epsg, x0, y0, x1, y1, nodata, nxdem, nydem, None)
    alt_dem = numpy.zeros((nydem, nxdem), dtype=numpy.float32)
    for (lat0, lon0) in itertools.product(
        (lat, lat - 1, lat + 1) if margin else (lat,),
        (lon, lon - 1, lon + 1) if margin else (lon,),
    ):
        verbose = True if (lat0 == lat and lon0 == lon) else False
        x = (180 + lon0) % 360
        y = 89 - lat0
        file_name = FNAMES.elevation_data(source, lat0, (lon0 + 180) % 360 - 180)
        if not world_tiles[y, x] and not os.path.exists(file_name):
            # No land in this tile: zero altitude is the right answer.
            tmparray = numpy.zeros((base, base), dtype=numpy.float32)
        elif not world_tiles[y, x]:
            # world_tiles.png is coarse: it calls sea some tiles with land
            # (Jan Mayen, Bjornoya, north Greenland), which were built flat
            # at 0 m although their file was in the library (#158). The
            # file is read; one without relief (only 0 m and voids, or one
            # constant value: some library files are such) is still sea.
            tmparray = read_elevation_from_file(
                file_name,
                lat0,
                (lon0 + 180) % 360 - 180,
                info_only,
                base,
                critical=verbose,
            )[-1]
            if not has_relief(tmparray):
                tmparray = numpy.zeros((base, base), dtype=numpy.float32)
            elif verbose:
                UI.vprint(
                    1, "   world_tiles.png calls this tile sea, but",
                    os.path.basename(file_name), "has land: it is used.",
                )
        elif ensure_elevation(source, lat0, (lon0 + 180) % 360 - 180, verbose):
            tmparray = read_elevation_from_file(
                file_name,
                lat0,
                (lon0 + 180) % 360 - 180,
                info_only,
                base,
                critical=verbose,
            )[-1]
        elif source == "View" and viewfinder_no_land(
            lat0, (lon0 + 180) % 360 - 180
        ):
            # In no Viewfinder archive: sea (see VIEW_NO_LAND_FILE).
            if verbose:
                UI.vprint(
                    1, "   No Viewfinder elevation data for this tile (no land):",
                    "zero altitude.",
                )
            tmparray = numpy.zeros((base, base), dtype=numpy.float32)
        elif verbose:
            raise DEMError(f"could not get {file_name} from source {source}")
        else:
            # A neighbour only fills the 36-sample margin; a flat margin is
            # worth a warning, not losing the tile.
            UI.lvprint(
                1,
                "    WARNING: could not get",
                file_name,
                "(neighbour tile) -> its margin is set to zero altitude.",
            )
            tmparray = numpy.zeros((base, base), dtype=numpy.float32)
        thinned = (
            thin_to_grid(tmparray, base)
            if overlap and tmparray.shape != (base, base)
            else None
        )
        if thinned is not None:
            UI.vprint(
                1,
                f"    {os.path.basename(file_name)} has a "
                f"{tmparray.shape[1]} x {tmparray.shape[0]} grid: 1 sample in "
                f"{(tmparray.shape[0] - 1) // (base - 1)} used per row and "
                "column (the 1\" grid; custom_dem would use all of it).",
            )
            tmparray = thinned
        if tmparray.shape != (base, base):
            # A grid that is no multiple of 1" (thin_to_grid): the
            # combined raster only takes 1" or 3" grids.
            msg = (
                f"{file_name} has a {tmparray.shape[1]} x {tmparray.shape[0]} "
                f"grid, the {source} source needs {base} x {base} or "
                "1201 x 1201; use custom_dem for other grids"
            )
            if verbose:
                raise DEMError(msg)
            UI.lvprint(1, "    WARNING:", msg, "-> margin set to zero altitude.")
            tmparray = numpy.zeros((base, base), dtype=numpy.float32)
        by = beyond
        ov = overlap
        if not margin:
            alt_dem[:, :] = tmparray
        elif lat0 == lat and lon0 == lon:
            alt_dem[by:-by, by:-by] = tmparray
        elif lat0 == lat and lon0 == lon - 1:
            alt_dem[by:-by, :by] = (
                tmparray[:, -by - ov : -ov] if ov else tmparray[:, -by:]
            )
        elif lat0 == lat and lon0 == lon + 1:
            alt_dem[by:-by, -by:] = (
                tmparray[:, ov : ov + by] if ov else tmparray[:, :by]
            )
        elif lat0 == lat + 1 and lon0 == lon:
            alt_dem[:by, by:-by] = (
                tmparray[-ov - by : -ov, :] if ov else tmparray[-by:, :]
            )
        elif lat0 == lat - 1 and lon0 == lon:
            alt_dem[-by:, by:-by] = (
                tmparray[ov : ov + by, :] if ov else tmparray[:by, :]
            )
        elif lat0 == lat + 1 and lon0 == lon - 1:
            alt_dem[:by, :by] = (
                tmparray[-ov - by : -ov, -ov - by : -ov]
                if ov
                else tmparray[-by:, -by:]
            )
        elif lat0 == lat + 1 and lon0 == lon + 1:
            alt_dem[:by, -by:] = (
                tmparray[-ov - by : -ov, ov : ov + by]
                if ov
                else tmparray[-by:, :by]
            )
        elif lat0 == lat - 1 and lon0 == lon - 1:
            alt_dem[-by:, :by] = (
                tmparray[ov : ov + by, -ov - by : -ov]
                if ov
                else tmparray[:by, -by:]
            )
        elif lat0 == lat - 1 and lon0 == lon + 1:
            alt_dem[-by:, -by:] = (
                tmparray[ov : ov + by, ov : ov + by]
                if ov
                else tmparray[:by, :by]
            )
    return (epsg, x0, y0, x1, y1, nodata, nxdem, nydem, alt_dem)

################################################################################
def raster_gaps_in_tile(x0, y0, x1, y1, nxdem, nydem):
    """Sides of the tile ([0, 1] x [0, 1], tile coordinates) that a raster
    with sample centres from (x0, y0) to (x1, y1) leaves uncovered.

    A gap up to one sample spacing is no gap: a grid of whole-tile samples
    often stops one sample short of the far edge (e.g. a Copernicus tile,
    3600 rows from the north edge down).
    """
    tol_x = (x1 - x0) / max(nxdem - 1, 1) + 1e-9
    tol_y = (y1 - y0) / max(nydem - 1, 1) + 1e-9
    gaps = []
    if x0 > tol_x:
        gaps.append("west")
    if x1 < 1 - tol_x:
        gaps.append("east")
    if y0 > tol_y:
        gaps.append("south")
    if y1 < 1 - tol_y:
        gaps.append("north")
    return gaps


# alt_vec_nostrict/alt_vec_strict index samples as uint16 (so at most 65535
# per side), and Triangle4XP indexes alt[ny * nxdem + nx] in a C int (so at
# most 2^31 - 1 samples in all, e.g. 46340 x 46340): a larger raster gave
# wrong altitudes silently (and needs several times its size in RAM per
# step anyway).
MAX_RASTER_SIDE = 65535
MAX_RASTER_SAMPLES = 2**31 - 1


################################################################################
def read_elevation_from_file(
    file_name, lat, lon, info_only=False, base_if_error=3601, critical=True
):
    """Read a DEM file.

    A read error raises DEMError when critical (the tile's own data);
    otherwise (a neighbour's margin, or info_only) it is replaced with zero
    altitude as before.
    """
    alt_dem = None
    if file_name[-4:].lower() == ".hgt":
        x0 = y0 = 0
        x1 = y1 = 1
        epsg = 4326
        nodata = -32768
        try:
            nxdem = nydem = int(round(sqrt(os.path.getsize(file_name) / 2)))
            if not info_only:
                alt_dem = (
                    numpy.fromfile(file_name, numpy.dtype(">i2"))
                    .astype(numpy.float32)
                    .reshape((nydem, nxdem))
                )
            if nxdem == 1201:
                nxdem = nydem = 3601
                if not info_only:
                    fill_nodata_values_with_nearest_neighbor(
                        alt_dem, nodata, file_name
                    )
                    alt_dem = upsample(alt_dem)
        except Exception as e:
            if critical and not info_only:
                raise DEMError(
                    f"in reading {file_name} ({type(e).__name__}: {e})"
                ) from e
            UI.lvprint(
                1,
                "    ERROR: in reading elevation from",
                file_name,
                f"({type(e).__name__}: {e})",
                "-> replaced with zero altitude.",
            )
            nxdem = nydem = base_if_error
            if not info_only:
                alt_dem = numpy.zeros(
                    (base_if_error, base_if_error), dtype=numpy.float32
                )

    elif file_name[-4:].lower() == ".raw":
        try:
            nxdem = nydem = int(round(sqrt(os.path.getsize(file_name) / 2)))
            with open(file_name, "rb") as f:
                alt = array.array("h")
                alt.fromfile(f, nxdem * nydem)
            if not info_only:
                alt_dem = numpy.asarray(alt, dtype=numpy.float32).reshape(
                    (nxdem, nydem)
                )[::-1]
        except (OSError, EOFError, ValueError) as e:
            # Missing/short .raw file (EOFError from array.fromfile) or a
            # size that doesn't make a square grid (reshape ValueError).
            if critical and not info_only:
                raise DEMError(
                    f"in reading {file_name} ({type(e).__name__}: {e})"
                ) from e
            UI.lvprint(
                1,
                "    ERROR: in reading elevation from",
                file_name,
                f"({type(e).__name__}: {e})",
                "-> replaced with zero altitude.",
            )
            nxdem = nydem = base_if_error
            if not info_only:
                alt_dem = numpy.zeros(
                    (base_if_error, base_if_error), dtype=numpy.float32
                )
        x0 = y0 = 0
        x1 = y1 = 1
        epsg = 4326
        nodata = -32768
    elif has_gdal:
        try:
            ds = gdal.Open(file_name)
            rs = ds.GetRasterBand(1)
            (nxdem, nydem) = (ds.RasterXSize, ds.RasterYSize)
            if max(nxdem, nydem) > MAX_RASTER_SIDE:
                raise ValueError(
                    f"raster is {nxdem} x {nydem} samples, at most "
                    f"{MAX_RASTER_SIDE} per side are supported: cut it to "
                    "the tile or resample it"
                )
            if nxdem * nydem > MAX_RASTER_SAMPLES:
                raise ValueError(
                    f"raster is {nxdem} x {nydem} samples, at most "
                    f"{MAX_RASTER_SAMPLES} in all are supported: cut it to "
                    "the tile or resample it"
                )
            if not info_only:
                alt_dem = rs.ReadAsArray().astype(numpy.float32)
            nodata = rs.GetNoDataValue()
            if nodata is None:
                UI.lvprint(
                    1,
                    "    WARNING: raster DEM", file_name, "does not advertise",
                    "its no_data value, assuming -32768.",
                )
                nodata = -32768
            else:  
                # elevations being stored as float32, we push the nodata to that 
                # framework too, and then replace no_data values by -32768 
                # anyway for uniformity
                nodata = numpy.float32(nodata)
                if not info_only:
                    alt_dem[alt_dem == nodata] = -32768
                nodata = -32768
            try:
                epsg = int(ds.GetProjection().split('"')[-2])
            except (IndexError, ValueError):
                UI.lvprint(
                    1,
                    "    WARNING: raster DEM", file_name, "does not advertise",
                    "its EPSG code, assuming 4326.",
                )
                epsg = 4326
            if epsg not in (
                4326,
                4269,
            ):  
            # let's be blind about 4269 which might be sufficiently close to 
            # 4326 for our purposes
                UI.lvprint(
                    1,
                    "    WARNING: unsupported EPSG code ",
                    epsg,
                    ". Only EPSG:4326 is supported, result is likely to ",
                    "be non sense.",
                )
            geo = ds.GetGeoTransform()
            # We are assuming AREA_OR_POINT is area here
            x0 = geo[0] + 0.5 * geo[1] - lon
            y1 = geo[3] + 0.5 * geo[5] - lat
            x1 = x0 + (nxdem - 1) * geo[1]
            y0 = y1 + (nydem - 1) * geo[5]
        except Exception as e:
            # GDAL raises RuntimeError (UseExceptions), plus file and value
            # errors from the code around it.
            if critical and not info_only:
                raise DEMError(
                    f"in reading {file_name} ({type(e).__name__}: {e})"
                ) from e
            UI.lvprint(
                1,
                "   ERROR: in reading ",
                file_name,
                f"({type(e).__name__}: {e})",
                "-> replaced with zero altitude.",
            )
            nxdem = nydem = base_if_error
            if not info_only:
                alt_dem = numpy.zeros(
                    (base_if_error, base_if_error), dtype=numpy.float32
                )
            x0 = y0 = 0
            x1 = y1 = 1
            epsg = 4326
            nodata = -32768
    elif not has_gdal:
        if critical and not info_only:
            raise DEMError(f"unsupported raster (install Gdal): {file_name}")
        UI.lvprint(
            1,
            "   WARNING: unsupported raster (install Gdal):",
            file_name,
            "-> replaced with zero altitude.",
        )
        nxdem = nydem = base_if_error
        if not info_only:
            alt_dem = numpy.zeros(
                (base_if_error, base_if_error), dtype=numpy.float32
            )
        x0 = y0 = 0
        x1 = y1 = 1
        epsg = 4326
        nodata = -32768
    return (epsg, x0, y0, x1, y1, nodata, nxdem, nydem, alt_dem)


##############################################################################

##############################################################################
# Viewfinder Panoramas (J. de Ferranti) publishes 1" (dem1) and 3" (dem3)
# archives per zone. Ortho4XP used to pick one from a hard-coded list of
# 1" zones and never tried the other: a zone published only at 1" (e.g.
# P22, south-west Greenland) gave a 404 and the tile failed, and zones
# published at both were downloaded at 3" outside the list.
VIEW_URL = "http://viewfinderpanoramas.org/dem{}/{}.zip"
VIEW_1S_SIZE = 3601 * 3601 * 2  # bytes of a 1" .hgt
# Zones that have no 1" archive (the server said 404), so that a 3" file
# is not checked for an upgrade at every build. Delete the file to check
# again.
VIEW_NO_1S_FILE = "viewfinder_no_dem1.txt"


def viewfinder_zone(lat, lon):
    """Name of the Viewfinder archive holding a 1x1 degree tile, e.g. P22.

    One letter per 4 degrees of latitude (S prefix in the south), one
    number per 6 degrees of longitude, as on the Viewfinder maps.
    """
    alphabet = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
    letter = alphabet[lat // 4] if lat >= 0 else "S" + alphabet[(-1 - lat) // 4]
    return f"{letter}{31 + lon // 6:02d}"


def viewfinder_resolutions(lat, lon):
    """Viewfinder resolutions to try, best first."""
    # Wellington Intl has missing elevation data in 1" resolution
    if (lat, lon) == (-42, 174):
        return (3,)
    return (1, 3)


def _no_1s_zones():
    try:
        with open(os.path.join(FNAMES.Elevation_dir, VIEW_NO_1S_FILE)) as f:
            return {line.strip() for line in f if line.strip()}
    except OSError:
        return set()


def _remember_no_1s(zone):
    try:
        os.makedirs(FNAMES.Elevation_dir, exist_ok=True)
        # One short line in append mode: parallel batch workers can add
        # zones at the same time; a duplicate line does no harm.
        with open(os.path.join(FNAMES.Elevation_dir, VIEW_NO_1S_FILE), "a") as f:
            f.write(zone + "\n")
    except OSError as e:
        UI.vprint(1, "    WARNING: could not record", zone, f"({e.strerror})")


# Viewfinder leaves tiles without land out of its zone archives, but
# Utils\world_tiles.png flags some of them as land (e.g. +15-061, open sea
# east of Dominica). Such a tile has no file to read and is sea: zero
# altitude is right, as for a tile world_tiles calls sea. Tiles found so
# far are listed here, so that later builds (and every neighbour) do not
# download the zone archive again; delete the file to check again.
VIEW_NO_LAND_FILE = "viewfinder_no_land.txt"


def _no_land_tiles():
    try:
        with open(os.path.join(FNAMES.Elevation_dir, VIEW_NO_LAND_FILE)) as f:
            return {line.strip() for line in f if line.strip()}
    except OSError:
        return set()


def viewfinder_no_land(lat, lon):
    """True when Viewfinder's archives were found not to hold this tile."""
    target = FNAMES.viewfinderpanorama(lat, lon)
    return (
        not os.path.exists(target)
        and os.path.basename(target) in _no_land_tiles()
    )


def world_tile_has_land(lat, lon):
    """The land flag of Utils\\world_tiles.png (coarse: some sea tiles are
    flagged as land, see VIEW_NO_LAND_FILE)."""
    world_tiles = numpy.array(
        Image.open(os.path.join(FNAMES.Utils_dir, "world_tiles.png"))
    )
    return bool(world_tiles[89 - lat, (180 + lon) % 360])


def hgt_is_flat_sea(path):
    """True when an .hgt holds only 0 m and voids: sea, no land at all.

    Some library files are such (S45E166.hgt of 2022: 3601 x 3601 zeros),
    so a tile of open sea was built as flat water (#143). Exactly zero, not
    "at most zero": land below sea level (the Caspian lowland, polders) has
    real negative heights. A file that is not a square 1", 3" or finer grid
    counts as land (doubt)."""
    try:
        size = os.path.getsize(path)
    except OSError:
        return False
    side = int(round((size // 2) ** 0.5))
    if size != 2 * side * side or (side - 1) % 1200 or side < 1201:
        return False
    try:
        data = numpy.fromfile(path, dtype=">i2")
    except (OSError, ValueError):
        return False
    return not numpy.any((data != 0) & (data != -32768))


def has_relief(a, nodata=-32768):
    """True when an elevation grid has at least two different heights
    besides voids: a file with one value everywhere (0 m sea, or junk
    such as some library files with 6128 m or -29 m in every post) holds
    no terrain."""
    valid = a[a != nodata]
    return bool(valid.size) and bool(valid.min() != valid.max())


def default_source_has_no_land(lat, lon):
    """True when the default elevation source gives the tile zero altitude
    everywhere because it has no land: sea in world_tiles.png and no
    Viewfinder file in the library, or in no Viewfinder archive (#40), or
    a library file with only 0 m and voids in it (#143).

    May download the tile's Viewfinder zone (as step 1 would anyway). False
    when in doubt, e.g. when that download fails.
    """
    if os.path.exists(FNAMES.generic_tif(lat, lon)):
        return False  # a user's own GeoTIFF is the default source then
    if os.path.exists(FNAMES.viewfinderpanorama(lat, lon)):
        return hgt_is_flat_sea(FNAMES.viewfinderpanorama(lat, lon))
    if not world_tile_has_land(lat, lon):
        return True
    if _ensure_viewfinder(lat, lon):
        return False
    return viewfinder_no_land(lat, lon)


def _remember_no_land(name):
    try:
        os.makedirs(FNAMES.Elevation_dir, exist_ok=True)
        # Append mode, like _remember_no_1s: parallel workers may add
        # lines at the same time, a duplicate does no harm.
        with open(os.path.join(FNAMES.Elevation_dir, VIEW_NO_LAND_FILE), "a") as f:
            f.write(name + "\n")
    except OSError as e:
        UI.vprint(1, "    WARNING: could not record", name, f"({e.strerror})")


def _ensure_viewfinder(lat, lon, verbose=True):
    """Make sure the Viewfinder .hgt of a tile is there, at the best
    resolution Viewfinder publishes; return 1 if a file is available.

    0 means no file: a download failed, or no archive holds the tile
    (then viewfinder_no_land() is True afterwards: the tile is sea)."""
    target = FNAMES.viewfinderpanorama(lat, lon)
    zone = viewfinder_zone(lat, lon)
    have = os.path.getsize(target) if os.path.exists(target) else 0
    resolutions = viewfinder_resolutions(lat, lon)
    if not have and viewfinder_no_land(lat, lon):
        UI.vprint(2, "   Viewfinder has no data (no land) for", target)
        return 0
    if have:
        # A 1" file (or a finer custom one) is the best there is; a 3" one
        # is upgraded when the zone has a 1" archive.
        if (
            have >= VIEW_1S_SIZE
            or 1 not in resolutions
            or zone in _no_1s_zones()
        ):
            UI.vprint(2, "   Recycling ", target)
            return 1
        resolutions = (1,)
    without_tile = []  # archives that came but do not hold the tile
    failed = False  # a request failed for another reason than a 404
    for resol in resolutions:
        url = VIEW_URL.format(resol, zone)
        UI.vprint(
            1,
            "    Downloading" if not have else "    Upgrading to 1\":",
            target,
            f"from Viewfinderpanoramas (J. de Ferranti), {zone} at {resol}\".",
        )
        r = http_request(url, "View", verbose)
        if not r:
            # Only a real 404 means there is no such archive: a server
            # that is down must not make a zone look 3"-only for good.
            if getattr(http_request, "not_found", False):
                if resol == 1:
                    _remember_no_1s(zone)
            else:
                failed = True
            continue
        _extract_viewfinder_zip(r.content)
        if have or os.path.exists(target):
            # With have, the archive replaced the file if it was finer.
            return 1
        without_tile.append(f"dem{resol}/{zone}")
    if have:
        UI.vprint(1, "    No 1\" archive for", zone, "- keeping", target)
        return 1
    if without_tile and not failed:
        # Every archive that exists came and none holds the tile.
        UI.lvprint(
            1, "    Viewfinder has no elevation data for",
            os.path.basename(target), "(not in", ", ".join(without_tile) + "):",
            "no land there, the tile is treated as sea (zero altitude).",
        )
        _remember_no_land(os.path.basename(target))
    elif without_tile:
        UI.lvprint(
            1, "    WARNING: the Viewfinder archive", ", ".join(without_tile),
            "does not contain", os.path.basename(target),
        )
    return 0


def _extract_viewfinder_zip(content):
    with zipfile.ZipFile(io.BytesIO(content), "r") as zip_ref:
        for f in zip_ref.filelist:
            fname = os.path.basename(f.filename)
            if not fname:
                continue
            try:
                lat0 = int(fname[1:3])
                lon0 = int(fname[4:7])
            except ValueError:
                UI.vprint(
                    2,
                    "      Archive contains the unknown file name",
                    fname,
                    "which is skipped.",
                )
                continue
            if ("S" in fname) or ("s" in fname):
                lat0 *= -1
            if ("W" in fname) or ("w" in fname):
                lon0 *= -1
            out_filename = FNAMES.viewfinderpanorama(lat0, lon0)
            # Only a smaller (coarser) file is replaced: a 1" or custom
            # finer file is not overwritten by a 3" archive, and a file
            # already at this resolution is left as it is (a zone archive
            # holds up to ~50 tiles, most of them already in the library).
            if (
                not os.path.exists(out_filename)
                or os.path.getsize(out_filename) < f.file_size
            ):
                os.makedirs(os.path.dirname(out_filename), exist_ok=True)
                UI.vprint(2, "      Extracting", out_filename)
                tmp_filename = FNAMES.temp_path_for(out_filename)
                with open(tmp_filename, "wb") as out:
                    out.write(zip_ref.open(f, "r").read())
                FNAMES.finish_temp_file(tmp_filename, out_filename)


##############################################################################
def ensure_elevation(source, lat, lon, verbose=True):
    if source == "View":
        return _ensure_viewfinder(lat, lon, verbose)
    elif source in ("SRTM", "ALOS"):
        if os.path.exists(FNAMES.elevation_data(source, lat, lon)):
            UI.vprint(
                2, "   Recycling ", FNAMES.elevation_data(source, lat, lon)
            )
            return 1
        UI.lvprint(
            1,
            "    WARNING: elevation source", source, "has no direct downloads",
            "any longer, tile", FNAMES.short_latlon(lat, lon),
        )
        return 0
    elif source in ("NED1", "NED1/3"):
        if os.path.exists(FNAMES.elevation_data(source, lat, lon)):
            UI.vprint(
                2, "   Recycling ", FNAMES.elevation_data(source, lat, lon)
            )
            return 1
        UI.vprint(
            1,
            "    Downloading ",
            FNAMES.elevation_data(source, lat, lon),
            "from USGS.",
        )
        nbr = "1" if source == "NED1" else "13"
        url_base = (
            "https://prd-tnm.s3.amazonaws.com/StagedProducts/Elevation/"
            + nbr + "/TIFF/current/"
        )
        tid = "n" if lat >= 0 else "s"
        tid = tid + str(abs(lat + 1)).zfill(2)
        tid = tid + ("w" if lon < 0 else "e")
        tid = tid + str(abs(lon)).zfill(3)
        url_base = url_base + tid + "/"
        usgs_name = (
            "USGS_" + nbr + "_" + tid + ".tif"
        )
        url = url_base + usgs_name
        r = http_request(url, source, verbose)
        if not r:
            return 0
        out_filename = FNAMES.elevation_data(source, lat, lon)
        tmp_filename = FNAMES.temp_path_for(out_filename)
        try:
            os.makedirs(os.path.dirname(out_filename), exist_ok=True)
            with open(tmp_filename, "wb") as out:
                out.write(r.content)
            FNAMES.finish_temp_file(tmp_filename, out_filename)
        except OSError:
            try:
                os.remove(tmp_filename)
            except OSError:
                pass
            return 0
    else:
        UI.vprint(1, "   ERROR: Unknown elevation source.")
        return 0
    return 1

################################################################################
def http_request(url, source, verbose=False):
    # Tells a caller that a 0 return was a real 404 (the file does not
    # exist), not a server that is down or a lost connection.
    http_request.not_found = False
    s = requests.Session()
    s.headers["User-Agent"] = user_agent
    tentative = 0
    while True:
        try:
            r = s.get(url, timeout=10)
            status_code = str(r)
            if "[20" in status_code:
                return r
            elif "[40" in status_code or "[30" in status_code:
                if verbose:
                    UI.vprint(2, "    Server said 'Not Found'")
                http_request.not_found = r.status_code == 404
                return 0
            elif "[5" in status_code:
                if verbose:
                    UI.vprint(
                        2, "    Server said 'Internal Error'.", status_code
                    )
            else:
                if verbose:
                    UI.vprint(2, status_code)
        except Exception as e:
            if verbose:
                UI.vprint(2, e)
        tentative += 1
        if tentative == 6:
            return 0
        UI.vprint(
            1,
            "    ",
            source,
            "server may be down or busy, new tentative in",
            2 ** tentative,
            "sec...",
        )
        time.sleep(2 ** tentative)

################################################################################
def fill_nodata_values_with_nearest_neighbor(alt_dem, nodata, what="", margin=0):
    """Fill no_data samples from their neighbours, at most 20 rounds.

    what names the data in messages (tile or file); margin is the width
    of the border taken from neighbour tiles (build_combined_raster), so
    that holes left only there are not reported as holes in the tile.
    """
    step = 0
    while (alt_dem == nodata).any():
        if not step:
            if numpy.sum(alt_dem == nodata) >= 10000:
                return 0
            UI.vprint(
                2,
                "    INFO: Elevation file contains voids, trying to fill ",
                "them recursively by nearest neighbour.",
            )
        else:
            UI.vprint(2, "    ", step)
        alt10 = numpy.roll(alt_dem, 1, axis=0)
        alt10[0] = alt_dem[0]
        alt20 = numpy.roll(alt_dem, -1, axis=0)
        alt20[-1] = alt_dem[-1]
        alt01 = numpy.roll(alt_dem, 1, axis=1)
        alt01[:, 0] = alt_dem[:, 0]
        alt02 = numpy.roll(alt_dem, -1, axis=1)
        alt02[:, -1] = alt_dem[:, -1]
        if (nodata < 0):
            atemp = numpy.maximum(alt10, alt20)
            atemp = numpy.maximum(atemp, alt01)
            atemp = numpy.maximum(atemp, alt02)
        else:
            atemp = numpy.minimum(alt10, alt20)
            atemp = numpy.minimum(atemp, alt01)
            atemp = numpy.minimum(atemp, alt02)
        alt_dem[alt_dem == nodata] = atemp[alt_dem == nodata]
        step += 1
        if step > 20:
            holes = alt_dem == nodata
            _report_unfilled_holes(holes, what, margin)
            alt_dem[holes] = 0
            break
    if step:
        UI.vprint(2, "    Done.")
    return 1


def _report_unfilled_holes(holes, what, margin):
    """Say where the holes left after 20 rounds are (set to zero next).

    The old WARNING named neither tile nor file, and it fired for every
    tile next to a largely void neighbour: a void 36 x 36 margin corner
    needs 36 rounds. Holes in the margin only shift the tile's edge
    interpolation, so they are an INFO; holes in the tile stay a logged
    WARNING.
    """
    total = int(holes.sum())
    ny, nx = holes.shape
    inside = int(holes[margin:ny - margin, margin:nx - margin].sum())
    where = what or "elevation raster"
    if inside:
        UI.lvprint(
            1,
            f"    WARNING: {where}: {inside} elevation samples in holes too "
            "big to fill -> set to zero altitude"
            + (f" (and {total - inside} in the margin from neighbour tiles)."
               if total > inside else "."),
        )
    else:
        UI.vprint(
            1,
            f"    INFO: {where}: {total} void elevation samples in the "
            f"{margin}-sample margin from neighbour tiles -> set to zero "
            "altitude (the tile itself has no holes left).",
        )

################################################################################
def hgt_samples(path):
    """Samples per side of an HGT file (1201 at 3", 3601 at 1"), from its
    size; 0 for any other file or none."""
    if not (path and path.lower().endswith(".hgt") and os.path.isfile(path)):
        return 0
    return int(round(sqrt(os.path.getsize(path) / 2)))


def upsample(alt_dem):
    # only implemented from 1201 to 3601, might be worth upgrading it some day
    alt_dem_tmp = numpy.zeros((3601, 3601), dtype=numpy.float32)
    for i in range(1201):
        alt_dem_tmp[3 * i, ::3] = alt_dem[i]
        alt_dem_tmp[3 * i, 1::3] = (
            2 / 3 * alt_dem[i, :-1] + 1 / 3 * alt_dem[i, 1:]
        )
        alt_dem_tmp[3 * i, 2::3] = (
            1 / 3 * alt_dem[i, :-1] + 2 / 3 * alt_dem[i, 1:]
        )
        if i == 1200:
            break
        alt_dem_tmp[3 * i + 1, ::3] = (
            2 / 3 * alt_dem[i] + 1 / 3 * alt_dem[i + 1]
        )
        alt_dem_tmp[3 * i + 2, ::3] = (
            1 / 3 * alt_dem[i] + 2 / 3 * alt_dem[i + 1]
        )
        alt_dem_tmp[3 * i + 1, 1::3] = (
            4 / 9 * alt_dem[i][:-1]
            + 2 / 9 * alt_dem[i, 1:]
            + 2 / 9 * alt_dem[i + 1, :-1]
            + 1 / 9 * alt_dem[i + 1, 1:]
        )
        alt_dem_tmp[3 * i + 2, 1::3] = (
            2 / 9 * alt_dem[i][:-1]
            + 1 / 9 * alt_dem[i, 1:]
            + 4 / 9 * alt_dem[i + 1, :-1]
            + 2 / 9 * alt_dem[i + 1, 1:]
        )
        alt_dem_tmp[3 * i + 1, 2::3] = (
            2 / 9 * alt_dem[i][:-1]
            + 4 / 9 * alt_dem[i, 1:]
            + 1 / 9 * alt_dem[i + 1, :-1]
            + 2 / 9 * alt_dem[i + 1, 1:]
        )
        alt_dem_tmp[3 * i + 2, 2::3] = (
            1 / 9 * alt_dem[i][:-1]
            + 2 / 9 * alt_dem[i, 1:]
            + 2 / 9 * alt_dem[i + 1, :-1]
            + 4 / 9 * alt_dem[i + 1, 1:]
        )
    return alt_dem_tmp

################################################################################
def smoothen(raster, pix_width, mask_im, preserve_boundary=True):
    if not pix_width:
        return raster
    if not mask_im:
        return raster
    tmp = numpy.array(raster)
    mask_array = numpy.array(mask_im, dtype=numpy.float32) / 255
    kernel = numpy.array(range(1, 2 * (pix_width + 1)))
    kernel[pix_width + 1 :] = range(pix_width, 0, -1)
    kernel = kernel / (pix_width + 1) ** 2
    tmp = tmp * mask_array
    tmpw = numpy.array(mask_array)
    for i in range(0, len(tmp)):
        tmp[i] = numpy.convolve(tmp[i], kernel)[pix_width:-pix_width]
        tmpw[i] = numpy.convolve(tmpw[i], kernel)[pix_width:-pix_width]
    tmp = tmp.transpose()
    tmpw = tmpw.transpose()
    for i in range(0, len(tmp)):
        tmp[i] = numpy.convolve(tmp[i], kernel)[pix_width:-pix_width]
        tmpw[i] = numpy.convolve(tmpw[i], kernel)[pix_width:-pix_width]
    tmp = tmp.transpose()
    tmpw = tmpw.transpose()
    tmp[mask_array != 0] = (
        mask_array[mask_array != 0]
        * tmp[mask_array != 0]
        / tmpw[mask_array != 0]
        + (1 - mask_array[mask_array != 0]) * raster[mask_array != 0]
    )
    if preserve_boundary:
        for i in range(pix_width):
            tmp[i] = (
                i / pix_width * tmp[i] + (pix_width - i) / pix_width * raster[i]
            )
            tmp[-i - 1] = (
                i / pix_width * tmp[-i - 1]
                + (pix_width - i) / pix_width * raster[-i - 1]
            )
        for i in range(pix_width):
            tmp[:, i] = (
                i / pix_width * tmp[:, i]
                + (pix_width - i) / pix_width * raster[:, i]
            )
            tmp[:, -i - 1] = (
                i / pix_width * tmp[:, -i - 1]
                + (pix_width - i) / pix_width * raster[:, -i - 1]
            )
    return raster * (mask_array == 0) + tmp * (mask_array != 0)
