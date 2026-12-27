import collections
import os
import time
from math import pi, sin, cos, sqrt, atan, exp
import numpy
from shapely import geometry, ops
from shapely.errors import ShapelyError

# from PIL import Image, ImageDraw, ImageFilter
import O4_DEM_Utils as DEM
import O4_UI_Utils as UI
import O4_OSM_Utils as OSM
import O4_Vector_Utils as VECT
import O4_File_Names as FNAMES
import O4_Geofabrik as GEOFABRIK
import O4_Geo_Utils as GEO
import O4_Airport_Utils as APT
import O4_Overlay_Utils as OVL
import O4_XP_Airports as XPAPT
import O4_Coast_Snap as COAST

good_imagery_list = ()

# build_poly_file's result for open sea (#41): nothing to build. Truthy, so
# a caller that only tests for failure does not report one; the pipelines
# (CLI, build_all, batches) stop the tile after step 1 on it.
SEA_ONLY = 2

# The Overpass queries of each cached OSM layer (OSM_data/<tile>/
# <tile>_<suffix>.osm.bz2). Module constants so that check_osm_cache.py asks
# the server for exactly what a build downloads.
COASTLINE_QUERIES = ('way["natural"="coastline"]',)
AIRPORT_QUERIES = (('node["aeroway"]', 'way["aeroway"]', 'rel["aeroway"]'),)
# A link road (ramp) goes with its road class: left out, the ramps of a
# levelled road followed the raw DEM and tilted at interchanges (#152).
BIG_ROAD_QUERIES = (
    'way["highway"="motorway"]',
    'way["highway"="motorway_link"]',
    'way["highway"="trunk"]',
    'way["highway"="trunk_link"]',
    'way["highway"="primary"]',
    'way["highway"="primary_link"]',
    'way["highway"="secondary"]',
    'way["highway"="secondary_link"]',
    'way["railway"="rail"]',
    'way["railway"="narrow_gauge"]',
    'way["railway"="light_rail"]',
)
WATER_QUERIES = (
    'rel["natural"="water"]',
    'rel["waterway"="riverbank"]',
    'way["natural"="water"]',
    'way["waterway"="riverbank"]',
    'way["waterway"="dock"]',
)


def small_road_queries(road_level):
    """Queries of the small_roads layer for road_level >= 2."""
    queries = ['way["highway"="tertiary"]', 'way["highway"="tertiary_link"]']
    if road_level >= 3:
        queries += [
            'way["highway"="unclassified"]',
            'way["highway"="residential"]',
            'way["highway"="living_street"]',
        ]
    if road_level >= 4:
        queries += ['way["highway"="service"]']
    if road_level >= 5:
        queries += ['way["highway"="track"]']
    return queries


################################################################################
def sea_only_tile(tile):
    """True when the tile is open sea, so a tile would add nothing to
    X-Plane's own ocean: the default elevation source has no land for it
    and OSM has no coastline in it.

    Such a tile cost a full step 1 (several Overpass layers, all empty)
    plus steps 2-3 for a DSF of flat water. Checked before any other
    download, with one Overpass request (cached as the coastline layer,
    which step 1 would download anyway). Any doubt means False: a custom
    elevation source or custom coastline, elevation data with land, a
    single coastline way. A failed request raises the red flag.
    """
    if tile.custom_dem not in ("", DEM.available_sources[1]):
        return False
    if os.path.isfile(FNAMES.custom_coastline(tile.lat, tile.lon)) or \
            os.path.isdir(FNAMES.custom_coastline_dir(tile.lat, tile.lon)):
        return False
    if not DEM.default_source_has_no_land(tile.lat, tile.lon):
        return False
    sea_layer = OSM.OSM_layer()
    if not OSM.OSM_queries_to_OSM_layer(
        COASTLINE_QUERIES,
        sea_layer,
        tile.lat,
        tile.lon,
        [],
        cached_suffix="coastline",
    ):
        return False
    return OSM.OSM_to_MultiLineString(sea_layer, tile.lat, tile.lon).is_empty


def _remove_empty_build_dir(tile):
    # Only the empty folder that was made for this run goes: an old build
    # of the tile is the user's to delete.
    try:
        os.rmdir(tile.build_dir)
    except OSError:
        pass


def neighbour_dem_setting(tile, lat, lon):
    """(custom_dem, fill_nodata) a build of tile (lat, lon) would use: its
    tile config's, else this tile's; None when this tile's custom_dem is a
    file of its own (no {latlon}) and the neighbour has no config."""
    source = None
    fill_nodata = tile.fill_nodata
    cbd = tile.custom_build_dir
    if not cbd or cbd.endswith(("/", "\\")):
        cfg = os.path.join(
            FNAMES.build_dir(lat, lon, cbd),
            "Ortho4XP_" + FNAMES.short_latlon(lat, lon) + ".cfg",
        )
        try:
            with open(cfg, "r", encoding="utf-8", errors="replace") as f:
                for line in f:
                    (key, _, value) = line.strip().partition("=")
                    if key == "custom_dem":
                        source = value
                    elif key == "fill_nodata":
                        fill_nodata = value == "True"
        except OSError:
            pass
    if source is None:
        if (tile.custom_dem and tile.custom_dem not in DEM.available_sources
                and "{latlon}" not in tile.custom_dem):
            return None
        source = tile.custom_dem
    return (source, fill_nodata or "to zero")


def built_neighbour_dem_setting(tile, lat, lon):
    """neighbour_dem_setting for a neighbour that has a tile config (is or
    will be built), else None: the edges are shared with tiles only, and
    no elevation (a Best file takes minutes) is made for a tile that is
    never built (#239)."""
    cbd = tile.custom_build_dir
    if cbd and not cbd.endswith(("/", "\\")):
        return None
    cfg = os.path.join(
        FNAMES.build_dir(lat, lon, cbd),
        "Ortho4XP_" + FNAMES.short_latlon(lat, lon) + ".cfg",
    )
    if not os.path.isfile(cfg):
        return None
    return neighbour_dem_setting(tile, lat, lon)


################################################################################
def build_poly_file(tile):
    if UI.is_working:
        return 0
    UI.is_working = 1
    UI.red_flag = 0
    # in case that was forgotten by the user
    tile.iterate = 0
    # update the lat/lon scaling factor in VECT
    VECT.scalx = cos((tile.lat + 0.5) * pi / 180)
    # Let's go !
    UI.logprint(
        "Step 1 for tile lat=", tile.lat, ", lon=", tile.lon, ": starting."
    )
    UI.vprint(
        0,
        "\nStep 1 : Building vector data for tile "
        + FNAMES.short_latlon(tile.lat, tile.lon)
        + " : \n--------\n",
    )
    timer = time.time()

    if not os.path.exists(tile.build_dir):
        os.makedirs(tile.build_dir)
    if not os.path.exists(FNAMES.osm_dir(tile.lat, tile.lon)):
        os.makedirs(FNAMES.osm_dir(tile.lat, tile.lon))
    node_file = FNAMES.input_node_file(tile)
    poly_file = FNAMES.input_poly_file(tile)
    vector_map = VECT.Vector_Map()

    if UI.red_flag:
        UI.exit_message_and_bottom_line()
        return 0

    # Missing OSM layers from Geofabrik's extracts first (#101); false
    # only on Stop, else whatever is still missing comes from Overpass.
    if not GEOFABRIK.prepare_tile(tile):
        UI.exit_message_and_bottom_line()
        return 0

    if sea_only_tile(tile):
        UI.lvprint(
            0,
            "   Tile", FNAMES.short_latlon(tile.lat, tile.lon),
            "is open sea (no land in the elevation data, no OSM coastline):",
            "nothing to build, skipped.",
        )
        _remove_empty_build_dir(tile)
        UI.timings_and_bottom_line(timer)
        UI.logprint(
            "Step 1 for tile lat=", tile.lat, ", lon=", tile.lon,
            ": sea only, skipped.",
        )
        return SEA_ONLY
    if UI.red_flag:
        UI.exit_message_and_bottom_line()
        return 0

    # Airports
    (apt_array, apt_area) = include_airports(vector_map, tile)
    UI.vprint(
        1, "   Number of edges at this point:", len(vector_map.dico_edges)
    )

    if UI.red_flag:
        UI.exit_message_and_bottom_line()
        return 0

    # Roads
    include_roads(vector_map, tile, apt_array, apt_area)
    if tile.road_level:
        UI.vprint(
            1, "   Number of edges at this point:", len(vector_map.dico_edges)
        )

    if UI.red_flag:
        UI.exit_message_and_bottom_line()
        return 0

    # Sea
    include_sea(vector_map, tile)
    UI.vprint(
        1, "   Number of edges at this point:", len(vector_map.dico_edges)
    )

    if UI.red_flag:
        UI.exit_message_and_bottom_line()
        return 0

    # Water
    include_water(vector_map, tile)
    UI.vprint(
        1, "   Number of edges at this point:", len(vector_map.dico_edges)
    )

    if UI.red_flag:
        UI.exit_message_and_bottom_line()
        return 0

    # Buildings
    # include_buildings(vector_map)
    # if UI.red_flag: UI.exit_message_and_bottom_line(); return 0

    # Orthogrid
    UI.vprint(0, "-> Inserting edges related to the orthophotos grid")
    xgrid = set()  # x coordinates of vertical grid lines
    ygrid = set()  # y coordinates of horizontal grid lines
    (til_xul, til_yul) = GEO.wgs84_to_orthogrid(
        tile.lat + 1, tile.lon, tile.mesh_zl
    )
    (til_xlr, til_ylr) = GEO.wgs84_to_orthogrid(
        tile.lat, tile.lon + 1, tile.mesh_zl
    )
    for til_x in range(til_xul + 16, til_xlr + 1, 16):
        pos_x = til_x / (2 ** (tile.mesh_zl - 1)) - 1
        xgrid.add(pos_x * 180 - tile.lon)
    for til_y in range(til_yul + 16, til_ylr + 1, 16):
        pos_y = 1 - (til_y) / (2 ** (tile.mesh_zl - 1))
        ygrid.add(360 / pi * atan(exp(pi * pos_y)) - 90 - tile.lat)

    xgrid.add(0)
    xgrid.add(1)
    ygrid.add(0)
    ygrid.add(1)
    xgrid = list(sorted(xgrid))
    ygrid = list(sorted(ygrid))
    eps = 2 ** -5
    ortho_network = geometry.MultiLineString(
        [geometry.LineString([(x, 0.0 - eps), (x, 1.0 + eps)]) for x in xgrid]
        + [geometry.LineString([(0.0 - eps, y), (1.0 + eps, y)]) for y in ygrid]
    )
    vector_map.encode_MultiLineString(
        ortho_network, tile.dem.alt_vec, "DUMMY", check=True, skip_cut=True
    )

    if UI.red_flag:
        UI.exit_message_and_bottom_line()
        return 0

    # Gluing edges
    UI.vprint(0, "-> Inserting additional boundary edges for gluing")
    segs = 2048
    gluing_network = geometry.MultiLineString(
        [
            geometry.LineString(
                [(x, 0) for x in numpy.arange(0, segs + 1) / segs]
            ),
            geometry.LineString(
                [(x, 1) for x in numpy.arange(0, segs + 1) / segs]
            ),
            geometry.LineString(
                [(0, y) for y in numpy.arange(0, segs + 1) / segs]
            ),
            geometry.LineString(
                [(1, y) for y in numpy.arange(0, segs + 1) / segs]
            ),
        ]
    )
    vector_map.encode_MultiLineString(
        gluing_network, tile.dem.alt_vec, "DUMMY", check=True, skip_cut=True
    )

    if UI.red_flag:
        UI.exit_message_and_bottom_line()
        return 0
    UI.vprint(0, "-> Transcription to the files ", poly_file, "and .node")
    if not vector_map.seeds:
        if tile.dem.alt_dem.max() >= 1:
            vector_map.seeds["SEA"] = [numpy.array([1000, 1000])]
        else:
            vector_map.seeds["SEA"] = [numpy.array([0.5, 0.5])]
    vector_map.snap_to_grid(9) 
    vector_map.write_node_file(node_file)
    vector_map.write_poly_file(poly_file)

    UI.vprint(
        1, "\nFinal number of constrained edges :", len(vector_map.dico_edges)
    )
    UI.timings_and_bottom_line(timer)
    UI.logprint(
        "Step 1 for tile lat=", tile.lat, ", lon=", tile.lon, ": normal exit."
    )
    return 1


################################################################################
def include_airports(vector_map, tile):
    UI.vprint(0, "-> Dealing with airports")
    airport_layer = OSM.OSM_layer()
    queries = AIRPORT_QUERIES
    tags_of_interest = GEOFABRIK.TAGS_OF_INTEREST["airports"]
    if not OSM.OSM_queries_to_OSM_layer(
        queries,
        airport_layer,
        tile.lat,
        tile.lon,
        tags_of_interest,
        cached_suffix="airports",
    ):
        return (0, 0)
    dico_airports = {}
    APT.discover_airport_names(airport_layer, dico_airports)
    APT.attach_surfaces_to_airports(airport_layer, dico_airports)
    APT.sort_and_reconstruct_runways(tile, airport_layer, dico_airports)
    APT.discard_unwanted_airports(tile, dico_airports)
    APT.build_hangar_areas(tile, airport_layer, dico_airports)
    APT.build_apron_areas(tile, airport_layer, dico_airports)
    APT.build_taxiway_areas(tile, airport_layer, dico_airports)
    APT.update_airport_boundaries(tile, dico_airports)
    APT.list_airports_and_runways(dico_airports)
    UI.vprint(1, "   Loading elevation data and smoothing it over airports.")
    try:
        tile.dem = DEM.DEM(
            tile.lat,
            tile.lon,
            tile.custom_dem,
            tile.fill_nodata or "to zero",
            info_only=False,
            # its border lines are the neighbours' too (#239)
            neighbours=lambda lat, lon: built_neighbour_dem_setting(
                tile, lat, lon),
        )
    except DEM.DEMError as e:
        # Building on with zero altitude gave a flat tile that a batch
        # reported as built.
        UI.lvprint(
            0,
            "   ERROR: Elevation data:",
            str(e) + (". Stopping: build the tile again when the data"
                      " service answers." if isinstance(e, DEM.NeighbourDEMError)
                      else ". The tile would be flat, stopping."),
        )
        UI.red_flag = True
        return (0, 0)
    xp_areas = XPAPT.flatten_areas_for_tile(
        tile, (OVL.custom_overlay_src, OVL.custom_overlay_src_alternate)
    )
    if UI.red_flag:
        return (0, 0)  # #259: X-Plane's apt.dat is missing
    # Before the airport smoothing, which writes the elevation file step 2
    # meshes from: the ramp around X-Plane's flat areas must be in it (#119).
    # Also around those just across the tile edge, so neighbours agree.
    dem_bounds = (tile.dem.x0, tile.dem.y0, tile.dem.x1, tile.dem.y1)
    ramped = XPAPT.ramp_dem_around_areas(
        tile.dem.alt_dem,
        dem_bounds,
        XPAPT.areas_without_user_patch(
            XPAPT.ramp_areas_for_tile(
                tile, (OVL.custom_overlay_src,
                       OVL.custom_overlay_src_alternate), dem_bounds),
            FNAMES.patch_dir(tile.lat, tile.lon),
            usable=_usable_patch,
        ),
        tile.lat,
    )
    if ramped:
        UI.vprint(1, f"   Elevation data ramped to {ramped} samples around "
                  "the airports X-Plane flattens.")
    fit_dem = APT.smooth_raster_over_airports(tile, dico_airports)
    (patches_area, patches_list) = include_patches(vector_map, tile)
    # The airports this mesh has flat at X-Plane's areas (a user patch wins
    # over X-Plane's area): their override without X-Plane's flatten (#123).
    XPAPT.write_marker(
        tile.build_dir, [a[0] for a in xp_areas if a[0] not in patches_list]
    )
    patches_area = include_xp_flatten_areas(
        vector_map, tile, xp_areas, dico_airports, patches_area, patches_list
    )
    # Runways across the tile's border: one profile in both tiles (#289),
    # from both tiles' own elevation, as the lakes there (#281).
    def built(lat, lon):
        return built_neighbour_dem_setting(tile, lat, lon)

    alt_at = DEM.AreaAltitudes(
        tile.dem, tile.lat, tile.lon, built,
        required=lambda lat, lon: built(lat, lon) is not None,
        own_source=(tile.custom_dem, tile.fill_nodata or "to zero"),
    )
    try:
        runway_taxiway_apron_area = APT.encode_runways_taxiways_and_aprons(
            tile, airport_layer, dico_airports, vector_map, patches_list,
            fit_dem=fit_dem,
            border=APT.border_runways(
                tile, dico_airports,
                lambda lat, lon: built(lat, lon) is not None, alt_at),
        )
    except DEM.DEMError as e:
        UI.lvprint(0, "   ERROR: Elevation data:", str(e) + ". Stopping:",
                   "build the tile again when the data service answers.")
        UI.red_flag = True
        return (0, 0)
    del alt_at
    treated_area = ops.unary_union([patches_area, runway_taxiway_apron_area])
    APT.encode_hangars(tile, dico_airports, vector_map, patches_list)
    APT.flatten_helipads(airport_layer, vector_map, tile, treated_area)
    # APT.encode_aprons(tile,dico_airports,vector_map)
    apt_array = APT.build_airport_array(tile, dico_airports)
    return (apt_array, treated_area)


################################################################################
# Which tilted roads max_levelled_segs is spent on first (#168). In file
# order, the tracks of a dense tile used most of it (+47+011: 72 %) and left
# tertiary and residential roads tilted. Roads X-Plane draws and autogen
# lines go first; tracks, often under forest, last.
ROAD_RANK = {
    "motorway": 0, "motorway_link": 0, "trunk": 1, "trunk_link": 1,
    "primary": 2, "primary_link": 2, "rail": 2, "light_rail": 2,
    "narrow_gauge": 2, "secondary": 3, "secondary_link": 3,
    "tertiary": 4, "tertiary_link": 4, "unclassified": 5, "residential": 5,
    "living_street": 6, "service": 7, "track": 8,
}
AIRPORT_RANK = -1


def road_class(tags):
    return tags.get("highway") or tags.get("railway") or "?"


def road_rank(cls):
    return ROAD_RANK.get(cls, max(ROAD_RANK.values()) + 1)


def within_budget(cands, cap):
    """Which of cands, (rank, banking, nodes) in file order, are levelled.

    By rank, then the most tilted, then file order, while the node count is
    under cap; rank AIRPORT_RANK always, and counted first. Under the cap
    that is every candidate, as with the file-order rule it replaces.
    """
    order = sorted(range(len(cands)),
                   key=lambda i: (cands[i][0], -cands[i][1], i))
    chosen = [False] * len(cands)
    used = 0
    for i in order:
        (rank, _, nodes) = cands[i]
        if rank != AIRPORT_RANK and used >= cap:
            continue
        chosen[i] = True
        used += nodes
    return chosen


class RoadBankingFilter:
    """Which road ways get levelled: the tilted ones (and any touching an
    airport), up to tile.max_levelled_segs nodes per layer, the most
    important first (#168). The tilted ways the cap leaves out are counted
    by class in left_out, so the log can say so (#150)."""

    def __init__(self, tile, apt_array):
        self.tile = tile
        self.apt_array = apt_array
        self.left_out = collections.Counter()

    @property
    def skipped(self):
        return sum(self.left_out.values())

    def _at_airport(self, point):
        (col, row) = numpy.minimum(
            numpy.maximum(numpy.round(point * 1000), 0), 1000
        )
        return bool(self.apt_array[int(1000 - row), int(col)])

    def banking(self, way):
        """Largest height change across a lane, in m (nodata ignored)."""
        tile = self.tile
        d = numpy.abs(
            tile.dem.alt_vec(way)
            - tile.dem.alt_vec(VECT.shift_way(way, tile.lane_width))
        )
        d = d[~numpy.isnan(d)]
        return float(d.max()) if d.size else 0.0

    def split(self, layer, tags_for_exclusion):
        """(levelled, other) MultiLineStrings of the layer's ways, each in
        file order; ways with a tag of tags_for_exclusion in neither."""
        tile = self.tile
        origin = numpy.array([[tile.lon, tile.lat]], dtype=numpy.float64)
        (lines, cands, classes) = ([], [], [])
        todo = len(layer.dicosmfirst["w"])
        step = int(todo / 100) + 1
        for (done, wayid) in enumerate(layer.dicosmfirst["w"]):
            if done % step == 0:
                UI.progress_bar(1, int(100 * done / todo))
            tags = layer.dicosmtags["w"].get(wayid, {})
            if tags_for_exclusion and not tags_for_exclusion.isdisjoint(tags):
                continue
            way = numpy.round(numpy.array(
                [layer.dicosmn[n] for n in layer.dicosmw[wayid]],
                dtype=numpy.float64) - origin, 7)
            try:
                line = geometry.LineString(way)
            except (ShapelyError, ValueError):
                continue
            if self._at_airport(way[0]) or self._at_airport(way[-1]):
                cand = (AIRPORT_RANK, 0.0, len(way))
            else:
                bank = self.banking(way)
                cand = ((road_rank(road_class(tags)), bank, len(way))
                        if bank >= tile.road_banking_limit else None)
            lines.append(line)
            cands.append(cand)
            classes.append(road_class(tags))
        UI.progress_bar(1, 100)
        idx = [i for (i, c) in enumerate(cands) if c]
        taken = within_budget([cands[i] for i in idx], tile.max_levelled_segs)
        chosen = {i for (i, t) in zip(idx, taken) if t}
        for i in idx:
            if i not in chosen:
                self.left_out[classes[i]] += 1
        UI.vprint(2, "      Number of filtered segs :",
                  sum(cands[i][2] for i in chosen))
        return (
            geometry.MultiLineString(
                [g for (i, g) in enumerate(lines) if i in chosen]),
            geometry.MultiLineString(
                [g for (i, g) in enumerate(lines) if i not in chosen]),
        )


def road_area_alt(dem, way, lane_width):
    """Altitudes of a levelled road area's outline (tile coordinates): the
    ground a lane width inside it, except on the tile's edge. There
    "inside" points into each tile, and the two tiles gave one border node
    the ground 3.5-5 m west and east of the line (a step of the road's
    gradient times 7-10 m, review 2026-12-23 step 1, V2); it takes the
    ground on the line itself, which the two tiles share (#239, #261)."""
    way = numpy.asarray(way, dtype=numpy.float64)
    alt = numpy.array(dem.alt_vec(VECT.shift_way(way, lane_width)),
                      dtype=numpy.float64)
    edge = ((numpy.abs(way[:, 0]) < 1e-9) | (numpy.abs(way[:, 0] - 1) < 1e-9)
            | (numpy.abs(way[:, 1]) < 1e-9)
            | (numpy.abs(way[:, 1] - 1) < 1e-9))
    if edge.any():
        alt.reshape(len(way), -1)[edge] = numpy.asarray(
            dem.alt_vec(way[edge]), dtype=numpy.float64).reshape(
                int(edge.sum()), -1)
    return alt


def include_roads(vector_map, tile, apt_array, apt_area):
    road_is_too_much_banked = RoadBankingFilter(tile, apt_array)

    def alt_vec_shift(way):
        return road_area_alt(tile.dem, way, tile.lane_width)

    if not tile.road_level:
        return
    UI.vprint(0, "-> Dealing with roads")
    tags_of_interest = GEOFABRIK.TAGS_OF_INTEREST["big_roads"]
    # Need to evaluate if including bridges is better or worse
    tags_for_exclusion = set(["bridge", "tunnel"])
    # tags_for_exclusion=set(["tunnel"])
    road_layer = OSM.OSM_layer()
    queries = BIG_ROAD_QUERIES
    if not OSM.OSM_queries_to_OSM_layer(
        queries,
        road_layer,
        tile.lat,
        tile.lon,
        tags_of_interest,
        cached_suffix="big_roads",
    ):
        return 0
    UI.vprint(1, "    * Checking which large roads need leveling.")
    (road_network_banked, road_network_flat) = road_is_too_much_banked.split(
        road_layer, tags_for_exclusion)
    if UI.red_flag:
        return 0
    if tile.road_level >= 2:
        road_layer = OSM.OSM_layer()
        queries = small_road_queries(tile.road_level)
        if not OSM.OSM_queries_to_OSM_layer(
            queries,
            road_layer,
            tile.lat,
            tile.lon,
            tags_of_interest,
            cached_suffix="small_roads",
        ):
            return 0
        UI.vprint(1, "    * Checking which smaller roads need leveling.")
        timer = time.time()
        (
            road_network_banked_2,
            road_network_flat_2,
        ) = road_is_too_much_banked.split(road_layer, tags_for_exclusion)
        UI.vprint(3, "Time for check :", time.time() - timer)
        road_network_banked = geometry.MultiLineString(
            list(road_network_banked.geoms) + list(road_network_banked_2.geoms)
        )
    if road_is_too_much_banked.skipped:
        # Each of the two road layers has its own cap (the count restarts).
        left_out = ", ".join(
            f"{n} {cls}" for (cls, n) in sorted(
                road_is_too_much_banked.left_out.items(),
                key=lambda kv: road_rank(kv[0]), reverse=True))
        UI.lvprint(
            1,
            f"   NOTE: max_levelled_segs ({tile.max_levelled_segs}) reached,"
            f" {road_is_too_much_banked.skipped} tilted road(s) not levelled"
            f" (they follow the terrain): {left_out}. The budget went to the"
            " larger roads first.",
        )
    if not road_network_banked.is_empty:
        UI.vprint(1, "    * Buffering banked road network as multipolygon.")
        timer = time.time()
        road_area = VECT.improved_buffer(
            road_network_banked.difference(
                VECT.improved_buffer(apt_area, tile.lane_width + 2, 0, 0)
            ),
            tile.lane_width,
            2,
            0.5,
            show_progress=True,
        )
        UI.vprint(3, "Time for improved buffering:", time.time() - timer)
        if UI.red_flag:
            return 0
        UI.vprint(1, "      Encoding it.")
        vector_map.encode_MultiPolygon(
            road_area, alt_vec_shift, "INTERP_ALT", check=True, refine=100
        )
        if UI.red_flag:
            return 0
    # Hack (23/02/2024 : seems better without actually, keep it just in case)
    if False and not road_network_flat.is_empty:
        road_network_flat = road_network_flat.difference(road_network_banked)
        road_network_flat = road_network_flat.difference(
            VECT.improved_buffer(apt_area, 15, 0, 0)
        ).simplify(0.00001)
        UI.vprint(
            1,
            "    * Encoding the remaining primary road network as linestrings.",
        )
        vector_map.encode_MultiLineString(
            road_network_flat, tile.dem.alt_vec, "DUMMY", check=True
        )
    return 1


################################################################################
RIVER_WATER = {"river", "stream", "canal", "ditch", "drain", "rapids"}


def is_river_water(tags):
    """Flowing water (OSM water=river and the like, the older
    waterway=riverbank) and docks: their shores stay as OSM has them in
    the shore snap (#177). A braided river's channels and gravel bars give
    the DEM no clear shore, and a dock's quays are walls."""
    return (tags.get("water") in RIVER_WATER
            or tags.get("waterway") in ("riverbank", "dock"))


def is_intermittent_water(tags):
    """Water often dry (a pan, a seasonal lake, a dam that empties): OSM
    intermittent=yes or seasonal=* (#151). As water it was flat, with
    X-Plane's water over the photo, where the photo mostly shows land."""
    return any(tags.get(k, "no") != "no" for k in ("intermittent", "seasonal"))


def drop_intermittent_water(water_layer):
    """Leave the intermittent water areas out of the layer (the ways and
    relations queried as water; the member ways of a relation are not
    built on their own). Returns how many were left out."""
    dropped = 0
    for otype in ("w", "r"):
        tags = water_layer.dicosmtags[otype]
        gone = {oid for oid in water_layer.dicosmfirst[otype]
                if is_intermittent_water(tags.get(oid, {}))}
        water_layer.dicosmfirst[otype] -= gone
        dropped += len(gone)
    return dropped


################################################################################
def include_sea(vector_map, tile):
    UI.vprint(0, "-> Dealing with coastline")
    sea_layer = OSM.OSM_layer()
    custom_source = False
    custom_coastline = FNAMES.custom_coastline(tile.lat, tile.lon)
    custom_coastline_dir = FNAMES.custom_coastline_dir(tile.lat, tile.lon)
    if os.path.isfile(custom_coastline):
        UI.vprint(1, "    * User defined custom coastline data detected.")
        if not sea_layer.update_dicosm(
                custom_coastline, input_tags=None, target_tags=None):
            # #257: the tile was built without it
            UI.lvprint(0, "ERROR: the custom file", custom_coastline,
                       "could not be read.")
            UI.red_flag = True
            return 0
        custom_source = True
    elif os.path.isdir(custom_coastline_dir):
        UI.vprint(
            1,
            "    * User defined custom coastline data detected ",
            "(multiple files).",
        )
        if not OSM.read_custom_osm_dir(
            sea_layer, custom_coastline_dir, custom_coastline
        ):
            return 0
        custom_source = True
    else:
        queries = COASTLINE_QUERIES
        tags_of_interest = GEOFABRIK.TAGS_OF_INTEREST["coastline"]
        if not OSM.OSM_queries_to_OSM_layer(
            queries,
            sea_layer,
            tile.lat,
            tile.lon,
            tags_of_interest,
            cached_suffix="coastline",
        ):
            return 0
    coastline = OSM.OSM_to_MultiLineString(sea_layer, tile.lat, tile.lon)
    if not custom_source:
        # OSM's coastline onto ArcticDEM's shore (opt-in, #175); a custom
        # coastline is the user's own and stays as it is
        coastline = COAST.apply(coastline, tile)
    if not coastline.is_empty:
        # 1) encoding the coastline
        UI.vprint(1, "    * Encoding coastline.")
        vector_map.encode_MultiLineString(
            VECT.cut_to_tile(coastline, strictly_inside=True),
            tile.dem.alt_vec,
            "SEA",
            check=True,
            refine=False,
        )
        UI.vprint(3, "...done.")
        # 2) finding seeds (transform multilinestring coastline to polygon
        # coastline linemerge being expensive we first set aside what is
        # already known to be closed loops
        UI.vprint(1, "    * Reconstructing its topology.")
        loops = geometry.MultiLineString(
            [line for line in coastline.geoms if line.is_ring]
        )
        remainder = VECT.ensure_MultiLineString(
            VECT.cut_to_tile(
                geometry.MultiLineString(
                    [line for line in coastline.geoms if not line.is_ring]
                ),
                strictly_inside=True,
            )
        )
        UI.vprint(3, "Linemerge...")
        if not remainder.is_empty:
            remainder = VECT.ensure_MultiLineString(ops.linemerge(remainder))
        UI.vprint(3, "...done.")
        coastline = geometry.MultiLineString(
            list(remainder.geoms) + list(loops.geoms)
        )
        sea_area = VECT.coastline_to_MultiPolygon(
            coastline, tile.lat, tile.lon, custom_source, tile.dem.alt_vec
        )
        if sea_area is None:
            # Building on gave a tile without any sea that a batch counted
            # as built; only the ERROR line above told (#51).
            UI.lvprint(
                0, "   ERROR: The coastline of tile",
                FNAMES.short_latlon(tile.lat, tile.lon),
                "cannot be closed (OSM data, or the custom coastline), the",
                "tile would have no sea, stopping. A custom coastline file",
                "can work around broken OSM data.",
            )
            UI.red_flag = True
            return 0
        sea_area = VECT.ensure_MultiPolygon(sea_area)
        if sea_area.geoms:
            UI.vprint(
                1, "      Found ", len(sea_area.geoms), "contiguous patch(es)."
            )
        for polygon in sea_area.geoms:
            seed = VECT.seed_point(polygon)
            if "SEA" in vector_map.seeds:
                vector_map.seeds["SEA"].append(seed)
            else:
                vector_map.seeds["SEA"] = [seed]
        added = add_island_peaks(vector_map, sea_area, tile)
        if added:
            UI.vprint(1, "      Added a top point to", added, "islet(s).")


# Islets up to this size (km2) whose DEM top is at least ISLAND_PEAK_MIN_
# HEIGHT (m) get a point at that top, kept ISLAND_PEAK_MARGIN (m) from the
# coast (#147).
ISLAND_PEAK_MAX_AREA = 1.0
ISLAND_PEAK_MIN_HEIGHT = 2.0
ISLAND_PEAK_MARGIN = 3.0


def add_island_peaks(vector_map, sea_area, tile):
    """Insert a node at the DEM top of each small island with no node
    inside it yet; returns how many.

    Such an islet is meshed from its coast nodes only, and step 2 sets
    every node of a sea triangle to 0 m: the whole islet ended at sea level
    (up to 0.06 km2 of land more than 5 m high per tile). Triangle4XP's
    curvature test does not split its triangles, which are already short.
    An island holding a node (a road, an airport, a patch) is left alone:
    it has inner points already, and a lone node in a levelled area would
    raise it (those areas take their altitude from the node attribute).
    """
    import shapely
    m2_per_deg2 = GEO.lat_to_m * GEO.lon_to_m(tile.lat + 0.5)
    margin = ISLAND_PEAK_MARGIN * GEO.m_to_lat
    step = VECT.dem_step(tile.dem)
    islands = [
        geometry.Polygon(ring)
        for polygon in sea_area.geoms
        for ring in polygon.interiors
    ]
    islands = [
        island for island in islands
        if island.is_valid
        and island.area * m2_per_deg2 <= ISLAND_PEAK_MAX_AREA * 1e6
    ]
    if not islands:
        return 0
    node_xy = numpy.array(list(vector_map.dico_nodes.keys()) or [(-9, -9)])
    tree = shapely.STRtree(shapely.points(node_xy))
    added = 0
    for island in islands:
        inner = island.buffer(-margin)
        if inner.is_empty:
            continue
        if len(tree.query(island, predicate="contains")):
            continue
        points = VECT.grid_points_inside(inner, step)
        if not len(points):
            points = numpy.array([inner.representative_point().coords[0]])
        z = numpy.asarray(tile.dem.alt_vec(points), dtype=numpy.float64)
        top = int(numpy.argmax(z))
        if z[top] < ISLAND_PEAK_MIN_HEIGHT:
            continue
        vector_map.insert_node(
            float(points[top][0]), float(points[top][1]), float(z[top])
        )
        added += 1
    return added


################################################################################
def km2_to_tile_area(km2, lat):
    """An area in km2 as the square tile-relative degrees polygons are in,
    at the middle of tile lat. min_area (km2) used to be compared as
    min_area / 10000 square degrees: 1,240 m2 at the equator for the
    default 0.001 km2, 700 m2 at +55, 310 m2 at +75 (#149)."""
    return km2 * 1e6 / (GEO.lat_to_m * GEO.lon_to_m(lat + 0.5))


################################################################################
def polygon_km2(pol, lat):
    """Area in km2 of a polygon in tile-relative degrees (tile lat), at
    its own latitude. At the tile's middle latitude, as it was, a lake
    across a tile border had a different area in each tile: Uddjaure
    (66.0 N) 204 km2 in +65+017 and 196 km2 in +66+017, so max_area (200)
    masked it like the sea in one and not the other (#240)."""
    if pol.is_empty:
        return 0.0
    return pol.area * GEO.lat_to_m * GEO.lon_to_m(lat + pol.centroid.y) / 1e6


def include_water(vector_map, tile):
    def filter_large_lakes(pol, osmid, dicosmtags):
        if polygon_km2(pol, tile.lat) < tile.max_area:
            return False
        area = int(polygon_km2(pol, tile.lat))
        if (osmid in dicosmtags) and ("name" in dicosmtags[osmid]):
            if dicosmtags[osmid]["name"] in good_imagery_list:
                UI.vprint(
                    1,
                    "      * ",
                    dicosmtags[osmid]["name"],
                    "kept will complete imagery although it is",
                    area,
                    "km^2.",
                )
                return False
            else:
                UI.vprint(
                    1,
                    "      * ",
                    dicosmtags[osmid]["name"],
                    "will be masked like the sea due to its large area of",
                    area,
                    "km^2.",
                )
                return True
        else:
            pt = (
                pol.exterior.coords[0]
                if "Multi" not in pol.geom_type
                else pol.geoms[0].exterior.coords[0]
            )
            UI.vprint(
                1,
                "      * ",
                "Some large OSM water patch close to lat=",
                "{:.2f}".format(pt[1] + tile.lat),
                "lon=",
                "{:.2f}".format(pt[0] + tile.lon),
                "will be masked due to its large area of",
                area,
                "km^2.",
            )
            return True

    min_water_area = km2_to_tile_area(tile.min_area, tile.lat)

    UI.vprint(0, "-> Dealing with inland water")
    water_layer = OSM.OSM_layer()
    custom_water = FNAMES.custom_water(tile.lat, tile.lon)
    custom_water_dir = FNAMES.custom_water_dir(tile.lat, tile.lon)
    if os.path.isfile(custom_water):
        UI.vprint(1, "    * User defined custom water data detected.")
        if not water_layer.update_dicosm(
                custom_water, input_tags=None, target_tags=None):
            # #257: the tile was built without it
            UI.lvprint(0, "ERROR: the custom file", custom_water,
                       "could not be read.")
            UI.red_flag = True
            return 0
    elif os.path.isdir(custom_water_dir):
        UI.vprint(
            1, "    * User defined custom water data detected (multiple files)."
        )
        if not OSM.read_custom_osm_dir(
            water_layer, custom_water_dir, custom_water
        ):
            return 0
    else:
        queries = WATER_QUERIES
        tags_of_interest = GEOFABRIK.TAGS_OF_INTEREST["water"]
        if not OSM.OSM_queries_to_OSM_layer(
            queries,
            water_layer,
            tile.lat,
            tile.lon,
            tags_of_interest,
            cached_suffix="water",
        ):
            return 0
    dropped = drop_intermittent_water(water_layer)
    if dropped:
        UI.vprint(1, f"    * {dropped} intermittent or seasonal water "
                  "area(s) left out (built as land).")
    UI.vprint(1, "    * Building water multipolygon.")
    rivers = []

    def large_lakes_noting_rivers(pol, osmid, dicosmtags):
        # the filter sees every water polygon with its tags: the rivers
        # are noted on the way (the decision is filter_large_lakes')
        if is_river_water(dicosmtags.get(osmid, {})):
            rivers.append(pol)
        return filter_large_lakes(pol, osmid, dicosmtags)

    (water_area, sea_equiv_area) = OSM.OSM_to_MultiPolygon(
        water_layer, tile.lat, tile.lon, large_lakes_noting_rivers
    )
    if not (os.path.isfile(custom_water) or os.path.isdir(custom_water_dir)):
        # OSM's lake shores onto ArcticDEM's (opt-in, #177); rivers, and
        # custom water (the user's own), stay as they are
        (water_area, sea_equiv_area) = COAST.apply_water(
            [water_area, sea_equiv_area], tile, fixed=rivers)
    lake_candidates = []
    inland = []  # drawn as X-Plane water with the photo over it
    if not water_area.is_empty:
        UI.vprint(1, "      Cleaning it.")
        try:
            (idx_water, dico_water) = VECT.MultiPolygon_to_Indexed_Polygons(
                water_area, merge_overlappings=tile.clean_bad_geometries
            )
        except Exception as e:
            # Returning quietly here left the tile without any inland water
            # (build_poly_file ignores the return value); stop instead.
            UI.lvprint(
                0, "   ERROR: could not clean the inland water geometry",
                f"({type(e).__name__}: {e}), stopping.",
            )
            UI.red_flag = True
            return 0
        UI.vprint(
            2, "      Number of water Multipolygons : " + str(len(dico_water))
        )
        lake_candidates += list(dico_water.values())
        inland = list(dico_water.values())
        UI.vprint(1, "      Encoding it.")
        vector_map.encode_MultiPolygon(
            dico_water,
            tile.dem.alt_vec,
            "WATER",
            area_limit=min_water_area,
            simplify=tile.water_simplification * GEO.m_to_lat,
            check=True,
            whole_area=True,
        )
    if not sea_equiv_area.is_empty:
        UI.vprint(
            1, "      Separate treatment for larger pieces requiring masks."
        )
        try:
            (idx_water, dico_water) = VECT.MultiPolygon_to_Indexed_Polygons(
                sea_equiv_area, merge_overlappings=tile.clean_bad_geometries
            )
        except Exception as e:
            # Same as above, for the large water bodies treated like sea.
            UI.lvprint(
                0, "   ERROR: could not clean the large water geometry",
                f"({type(e).__name__}: {e}), stopping.",
            )
            UI.red_flag = True
            return 0
        UI.vprint(
            2, "      Number of water Multipolygons : " + str(len(dico_water))
        )
        lake_candidates += list(dico_water.values())
        UI.vprint(1, "      Encoding them.")
        vector_map.encode_MultiPolygon(
            dico_water,
            tile.dem.alt_vec,
            "SEA_EQUIV",
            area_limit=min_water_area,
            simplify=tile.water_simplification * GEO.m_to_lat,
            check=True,
            whole_area=True,
        )
    # Written also when empty: the tile then knows there is none (#284).
    try:
        VECT.write_border_water(
            FNAMES.border_water_file(tile.build_dir, tile.lat, tile.lon),
            VECT.border_water(inland, min_water_area))
    except OSError as e:
        UI.lvprint(1, "   WARNING: the lakes over the tile's border were not",
                   f"written ({e}); lakes may change colour at the border.")
    # Written also when empty, so that step 2 never reads the lakes of an
    # earlier step 1 (#148).
    # Whole lakes within the 3x3 tiles, sampled on the neighbours' elevation
    # too: a lake crossing the border gets one level in both tiles (#233).
    alt_at = DEM.AreaAltitudes(
        tile.dem, tile.lat, tile.lon,
        lambda lat, lon: neighbour_dem_setting(tile, lat, lon),
        required=lambda lat, lon: built_neighbour_dem_setting(
            tile, lat, lon) is not None,
        # both tiles of a border must see the same samples (#281)
        own_source=(tile.custom_dem, tile.fill_nodata or "to zero"),
    )
    try:
        lakes = VECT.lake_levels(
            (VECT.cut_to_tile(pol, -1, 2, -1, 2) for pol in lake_candidates),
            tile.dem,
            min_water_area,
            alt_at,
        )
    except DEM.DEMError as e:
        UI.lvprint(0, "   ERROR: Elevation data:", str(e) + ". Stopping:",
                   "build the tile again when the data service answers.")
        UI.red_flag = True
        return 0
    del alt_at
    UI.vprint(1, "      Lakes levelled flat:", len(lakes))
    try:
        VECT.write_lake_levels(FNAMES.lake_file(tile), lakes)
    except OSError as e:
        UI.lvprint(1, "   WARNING: the lake levels were not written",
                   f"({e}); step 2 smooths lakes as before.")
    return 1


################################################################################
def include_xp_flatten_areas(
    vector_map, tile, areas, dico_airports, patches_area, patches_list
):
    """Build the areas X-Plane flattens (apt.dat "flatten 1" airports) flat
    at the airport elevation, like a patch with cst_alt_abs, so X-Plane's
    flat ground meets the mesh with slopes instead of vertical walls. A user
    patch named after the airport (Patches/<tile>/<ICAO>.patch.osm) wins.
    The OSM runways, taxiways and aprons inside such an area are not
    levelled again (they would get altitudes from the elevation data).
    The elevation data around them was ramped to their height before
    (XPAPT.ramp_dem_around_areas, #119). areas: XPAPT.flatten_areas_for_tile.
    Returns patches_area with the areas added; patches_list gets the keys
    of the OSM airports to leave out of encode_runways_taxiways_and_aprons.
    """
    for icao, elev, area in areas:
        if icao in patches_list:
            UI.vprint(1, f"   {icao}: user patch used, not X-Plane's flatten "
                      "area.")
            continue
        for pol in area.geoms:
            for ring in [pol.exterior] + list(pol.interiors):
                way = numpy.array(ring.coords, dtype=float)
                alti = numpy.full((len(way), 1), float(elev))
                vector_map.insert_way(
                    numpy.hstack([way, alti]), "INTERP_ALT", check=True
                )
            seed = VECT.seed_point(pol)
            vector_map.seeds.setdefault("INTERP_ALT", []).append(seed)
        patches_area = patches_area.union(area)
        inside = []
        for key, apt in dico_airports.items():
            if key in patches_list:
                continue
            surfaces = ops.unary_union(
                [apt["runway"][0], apt["taxiway"][0], apt["apron"][0]]
            )
            if not surfaces.is_empty and surfaces.intersection(area).area > 0:
                patches_list.append(key)
                inside.append(str(key))
        UI.lvprint(
            1,
            f"   Airport {icao}: built flat at {elev} m inside X-Plane's "
            f"airport boundary ({XPAPT.degrees_area_to_km2(area.area, tile.lat):.2f}"
            " km2 in this tile; apt.dat has flatten 1; sloped back to the"
            f" elevation data within {XPAPT.FLATTEN_RAMP_M:.0f} m around it)"
            + (f", OSM surfaces of {', '.join(inside)} not levelled"
               if inside else "") + ".",
        )
    return patches_area


def _usable_patch(path):
    """Whether include_patches will apply this patch file: it exists and
    reads (a broken one is skipped there, #54)."""
    if not os.path.isfile(path):
        return False
    try:
        return bool(OSM.OSM_layer().update_dicosm(
            path, input_tags=None, target_tags=None))
    except Exception:  # user-made file: as include_patches, any error
        return False


################################################################################
def include_patches(vector_map, tile):
    def tanh_profile(alpha, x):
        return (numpy.tanh((x - 0.5) * alpha) / numpy.tanh(0.5 * alpha) + 1) / 2

    def spline_profile(x):
        return 3 * x ** 2 - 2 * x ** 3

    def plane_profile(x):
        return x

    patches_list = []
    patches_area = geometry.Polygon()
    patch_dir = FNAMES.patch_dir(tile.lat, tile.lon)
    if not os.path.exists(patch_dir):
        return (patches_area, patches_list)
    for pfile_name in os.listdir(patch_dir):
        if pfile_name[-10:] != ".patch.osm":
            continue
        UI.vprint(1, "   Patching", pfile_name)
        patch_layer = OSM.OSM_layer()
        try:
            if not patch_layer.update_dicosm(
                os.path.join(patch_dir, pfile_name),
                input_tags=None,
                target_tags=None,
            ):
                raise ValueError("unreadable, or no closing </osm> tag")
        except Exception as e:
            # User-made patch file: any parse error only skips this patch.
            # It used to say "skipped" and then apply the part read so far
            # (#54). Logged: the tile then lacks what the patch asked for.
            UI.lvprint(
                1, "   WARNING: Error in patch", pfile_name,
                f"({type(e).__name__}: {e}), skipped.",
            )
            continue
        patches_list.append(pfile_name[:-10])
        dw = patch_layer.dicosmw
        dn = patch_layer.dicosmn
        df = patch_layer.dicosmfirst
        dt = patch_layer.dicosmtags
        # reorganize them so that untagged dummy ways are treated last (due to
        # altitude being first done kept for all)
        # waylist=list(set(dw).intersection(df['w']).intersection(dt['w']))+
        # list(set(dw).intersection(df['w']).difference(dt['w']))
        # HACK
        waylist = tuple(df["w"].intersection(dt["w"])) + tuple(
            df["w"].difference(dt["w"])
        )
        for wayid in waylist:
            way = numpy.array(
                [dn[nodeid] for nodeid in dw[wayid]], dtype=float
            )
            way = way - numpy.array([[tile.lon, tile.lat]])
            alti_way_orig = tile.dem.alt_vec(way)
            cplx_way = False
            if wayid in dt["w"]:
                wtags = dt["w"][wayid]
                if "cst_alt_abs" in wtags:
                    alti_way = numpy.ones((len(way), 1)) * float(
                        wtags["cst_alt_abs"]
                    )
                elif "cst_alt_rel" in wtags:
                    alti_way = numpy.ones((len(way), 1)) * (
                        numpy.mean(tile.dem.alt_vec(way))
                        + float(wtags["cst_alt_rel"])
                    )
                elif "var_alt_rel" in wtags:
                    alti_way = alti_way_orig + float(wtags["var_alt_rel"])
                elif (
                    "altitude" in wtags
                ):  # deprecated : for backward compatibility only
                    try:
                        alti_way = numpy.ones((len(way), 1)) * float(
                            wtags["altitude"]
                        )
                    except ValueError:
                        alti_way = numpy.ones((len(way), 1)) * numpy.mean(
                            tile.dem.alt_vec(way)
                        )
                elif "altitude_high" in wtags:
                    cplx_way = True
                    if len(way) != 5 or (way[0] != way[-1]).any():
                        UI.vprint(
                            1,
                            "    Wrong number of nodes or non closed way for ",
                            "a altitude_high/altitude_low polygon, skipped.",
                        )
                        continue
                    short_high = way[-2:]
                    short_low = way[1:3]
                    try:
                        altitude_high = float(wtags["altitude_high"])
                        altitude_low = float(wtags["altitude_low"])
                    except (KeyError, ValueError):
                        altitude_high = tile.dem.alt_vec(short_high).mean()
                        altitude_low = tile.dem.alt_vec(short_low).mean()
                    try:
                        cell_size = float(wtags["cell_size"])
                    except (KeyError, ValueError):
                        cell_size = 10
                    try:
                        rnw_profile = wtags["profile"]
                    except KeyError:
                        rnw_profile = "plane"
                    try:
                        alpha = float(wtags["steepness"])
                    except (KeyError, ValueError):
                        alpha = 2
                    if "tanh" in rnw_profile:
                        rnw_profile = lambda x: tanh_profile(alpha, x)
                    elif rnw_profile == "spline":
                        rnw_profile = spline_profile
                    else:
                        rnw_profile = plane_profile
                    rnw_vect = (
                        short_high[0]
                        + short_high[1]
                        - short_low[0]
                        - short_low[1]
                    ) / 2
                    rnw_length = (
                        sqrt(
                            rnw_vect[0] ** 2 * cos(tile.lat * pi / 180) ** 2
                            + rnw_vect[1] ** 2
                        )
                        * 111120
                    )
                    cuts_long = int(rnw_length / cell_size)
                    if cuts_long:
                        cuts_long += 1
                        way = numpy.array(
                            [
                                way[0] + i / cuts_long * (way[1] - way[0])
                                for i in range(cuts_long)
                            ]
                            + [way[1]]
                            + [
                                way[2] + i / cuts_long * (way[3] - way[2])
                                for i in range(cuts_long)
                            ]
                            + [way[3], way[4]]
                        )
                        alti_way = numpy.array(
                            [
                                altitude_high
                                - rnw_profile(i / cuts_long)
                                * (altitude_high - altitude_low)
                                for i in range(cuts_long + 1)
                            ]
                        )
                        alti_way = numpy.hstack(
                            [alti_way, alti_way[::-1], alti_way[0]]
                        )
                else:
                    alti_way = alti_way_orig
            else:
                alti_way = alti_way_orig
            if not cplx_way:
                for i in range(len(way)):
                    nodeid = dw[wayid][i]
                    if nodeid in dt["n"]:
                        ntags = dt["n"][nodeid]
                        if "alt_abs" in ntags:
                            alti_way[i] = float(ntags["alt_abs"])
                        elif "alt_rel" in ntags:
                            alti_way[i] = alti_way_orig[i] + float(
                                ntags["alt_rel"]
                            )
            alti_way = alti_way.reshape((len(alti_way), 1))
            if (way[0] == way[-1]).all():
                try:
                    pol = geometry.Polygon(way)
                    if pol.is_valid and pol.area:
                        patches_area = patches_area.union(pol)
                        vector_map.insert_way(
                            numpy.hstack([way, alti_way]),
                            "INTERP_ALT",
                            check=True,
                        )
                        seed = VECT.seed_point(pol)
                        if "INTERP_ALT" in vector_map.seeds:
                            vector_map.seeds["INTERP_ALT"].append(seed)
                        else:
                            vector_map.seeds["INTERP_ALT"] = [seed]
                        if cplx_way and cuts_long:
                            for i in range(1, cuts_long):
                                id0 = vector_map.dico_nodes[tuple(way[i])]
                                id1 = vector_map.dico_nodes[tuple(way[-2 - i])]
                                vector_map.insert_edge(
                                    id0,
                                    id1,
                                    vector_map.dico_attributes["DUMMY"],
                                )
                    else:
                        UI.vprint(2, "     Skipping invalid patch polygon.")
                except Exception as e:
                    # Geometry from user patch data (shapely, vector map).
                    UI.vprint(
                        2, "     Skipping invalid patch polygon",
                        f"({type(e).__name__}: {e}).",
                    )
            else:
                vector_map.insert_way(
                    numpy.hstack([way, alti_way]), "DUMMY", check=True
                )
    for pdir_name in os.listdir(patch_dir):
        if not os.path.isdir(os.path.join(patch_dir, pdir_name)):
            continue
        UI.vprint(1, "   Including OBJ8 objects from", pdir_name)
        patches_list.append(pdir_name)
        for pfile_name in os.listdir(os.path.join(patch_dir, pdir_name)):
            pfile_namelong = os.path.join(patch_dir, pdir_name, pfile_name)
            try:
                # errors="replace": a texture or Thumbs.db next to the
                # objects raised UnicodeDecodeError and failed step 1 (#226);
                # it has no ANCHOR line and is skipped below.
                with open(pfile_namelong, "r", errors="replace") as pfile:
                    firstline = pfile.readline()
            except OSError:
                continue
            if "ANCHOR" not in firstline:
                UI.vprint(
                    1,
                    "     Object ",
                    pfile_name,
                    " is missing an ANCHOR in its first line, skipping it.",
                )
                continue
            try:
                (lon_anchor, lat_anchor, alt_anchor, heading_anchor) = [
                    float(x) for x in firstline.split()[1:]
                ]
            except ValueError:
                try:
                    (lon_anchor, lat_anchor, heading_anchor) = [
                        float(x) for x in firstline.split()[1:]
                    ]
                    alt_anchor = tile.dem.alt(
                        (lon_anchor - tile.lon, lat_anchor - tile.lat)
                    )
                except ValueError:
                    UI.vprint(
                        1,
                        "     Anchor wrongly encode for : ",
                        pfile_name,
                        " skipping that one.",
                    )
                    continue
            patches_area = patches_area.union(
                keep_obj8(
                    lat_anchor,
                    lon_anchor,
                    alt_anchor,
                    heading_anchor,
                    pfile_namelong,
                    vector_map,
                    tile,
                )
            )
    return (patches_area, patches_list)


################################################################################
def keep_obj8(
    lat_anchor,
    lon_anchor,
    alt_anchor,
    heading_anchor,
    objfile_name,
    vector_map,
    tile,
):
    dico_idx_nodes = {}
    idx_node = 0
    dico_index = {}
    index = 0
    # Footprint added to the patch area; stays empty when the file has no
    # usable TRIS (returning an unassigned name used to crash step 1).
    multipol = geometry.Polygon()
    latscale = GEO.m_to_lat
    lonscale = latscale / cos(lat_anchor * pi / 180)
    with open(objfile_name, "r") as f:
        for line in f.readlines():
            if line[0:2] == "VT":
                (xo, yo, zo) = [float(s) for s in line.split()[1:4]]
                Xo = xo * cos(heading_anchor * pi / 180) - zo * sin(
                    heading_anchor * pi / 180
                )
                Zo = xo * sin(heading_anchor * pi / 180) + zo * cos(
                    heading_anchor * pi / 180
                )
                y = numpy.round(lat_anchor - latscale * float(Zo) - tile.lat, 7)
                x = numpy.round(lon_anchor + lonscale * float(Xo) - tile.lon, 7)
                z = yo + alt_anchor
                dico_idx_nodes[idx_node] = vector_map.insert_node(x, y, z)
                idx_node += 1
            elif line[0:3] == "IDX":
                dico_index[index] = [int(x) for x in line.split()[1:]]
                index += 1
            elif line[0:4] == "TRIS":
                (offset, count) = [int(x) for x in line.split()[1:3]]
                list = []
                count_tmp = 0
                try:
                    polist = []
                    while count_tmp < count:
                        list += dico_index[offset]
                        count_tmp += len(dico_index[offset])
                        offset += 1
                    for j in range(count // 3):
                        (a, b, c) = [
                            dico_idx_nodes[x] for x in list[3 * j : 3 * j + 3]
                        ]
                        if a == b or a == c or b == c:
                            continue
                        for (initp, endp) in ((a, b), (b, c), (c, a)):
                            vector_map.insert_edge(
                                initp,
                                endp,
                                vector_map.dico_attributes["INTERP_ALT"],
                                check=True,
                            )
                        seed = (
                            numpy.array(vector_map.nodes_dico[a])
                            + numpy.array(vector_map.nodes_dico[b])
                            + numpy.array(vector_map.nodes_dico[c])
                        ) / 3
                        if "INTERP_ALT" in vector_map.seeds:
                            vector_map.seeds["INTERP_ALT"].append(seed)
                        else:
                            vector_map.seeds["INTERP_ALT"] = [seed]
                        polist.append(
                            geometry.Polygon(
                                [
                                    vector_map.nodes_dico[a],
                                    vector_map.nodes_dico[b],
                                    vector_map.nodes_dico[c],
                                    vector_map.nodes_dico[a],
                                ]
                            )
                        )
                    multipol = VECT.ensure_MultiPolygon(ops.unary_union(polist))
                except Exception as e:
                    # Malformed OBJ8 indices or geometry: the object's footprint
                    # is then missing from the mesh, which used to go unnoticed.
                    UI.vprint(
                        1, "     WARNING: could not use the triangles of",
                        objfile_name, f"({type(e).__name__}: {e}).",
                    )
    return multipol
