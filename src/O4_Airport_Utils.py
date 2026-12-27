import pickle
from math import floor, ceil, pi, cos, sin
from types import SimpleNamespace
import numpy
from shapely import geometry, affinity, ops
from PIL import Image, ImageDraw
from rtree import index
import O4_UI_Utils as UI
import O4_Vector_Utils as VECT
import O4_Geo_Utils as GEO
import O4_DEM_Utils as DEM
import O4_File_Names as FNAMES

runway_chunks = 100  # how much chunks to split a runway longitudinally, ...
chunk_min_size = (
    10  # as long as the chunks do not get smaller than this (in meters) .
)

# OSM lifecycle prefixes: "abandoned:aeroway=airstrip" is a former strip,
# not an airport (#161, upstream oscarpilote #289). Airfields tagged
# aeroway=aerodrome with abandoned=yes or disused=yes stay airports: the
# strip is there and flat (many WWII fields of the Pacific tiles).
LIFECYCLE_PREFIXES = ("abandoned", "disused", "was", "razed", "demolished",
                      "removed", "destroyed", "historic", "construction",
                      "proposed")


def is_aerodrome_tags(tags):
    """An airport or airstrip by its tags. Any key counts, as before (some
    airports carry the value under another key than aeroway), except a
    lifecycle-prefixed one."""
    return any(
        v in ("aerodrome", "airstrip")
        and k.split(":", 1)[0] not in LIFECYCLE_PREFIXES
        for (k, v) in tags.items()
    )


################################################################################
def is_airstrip_line(airport_layer, wayid):
    """An aeroway=airstrip way that is not closed: the strip's centre line
    (LINZ draws New Zealand's bush strips as two-node lines with a width),
    so a runway, not an airport area. As an area it cannot make a polygon
    (two nodes) or only a sliver, and the strip used to be dropped with an
    "erroneous tag marked aerodrome" WARNING."""
    tags = airport_layer.dicosmtags["w"].get(wayid, {})
    nodes = airport_layer.dicosmw.get(wayid)
    return (
        tags.get("aeroway") == "airstrip"
        and bool(nodes)
        and len(nodes) >= 2
        and nodes[0] != nodes[-1]
    )


def discover_airport_names(airport_layer, dico_airports):
    for osmtype in ("r", "w", "n"):
        for osmid in (
            x
            for x in airport_layer.dicosmtags[osmtype]
            if is_aerodrome_tags(airport_layer.dicosmtags[osmtype][x])
            and not (osmtype == "w" and is_airstrip_line(airport_layer, x))
        ):
            key = None
            if "icao" in airport_layer.dicosmtags[osmtype][osmid]:
                key = airport_layer.dicosmtags[osmtype][osmid]["icao"][:4]
                if key in dico_airports:
                    continue
                dico_airports[key] = {"key_type": "icao"}
            elif "iata" in airport_layer.dicosmtags[osmtype][osmid]:
                key = airport_layer.dicosmtags[osmtype][osmid]["iata"][:3]
                if key in dico_airports:
                    continue
                dico_airports[key] = {"key_type": "iata"}
            elif "local_ref" in airport_layer.dicosmtags[osmtype][osmid]:
                key = airport_layer.dicosmtags[osmtype][osmid]["local_ref"]
                if key in dico_airports:
                    continue
                dico_airports[key] = {"key_type": "local_ref"}
            if "name:en" in airport_layer.dicosmtags[osmtype][osmid]:
                name = (
                    airport_layer.dicosmtags[osmtype][osmid]["name:en"]
                    .replace("&quot;", '"')
                    .replace("&apos;", "'")
                )
            elif "name:alt" in airport_layer.dicosmtags[osmtype][osmid]:
                name = (
                    airport_layer.dicosmtags[osmtype][osmid]["name:alt"]
                    .replace("&quot;", '"')
                    .replace("&apos;", "'")
                )
            elif "name" in airport_layer.dicosmtags[osmtype][osmid]:
                name = (
                    airport_layer.dicosmtags[osmtype][osmid]["name"]
                    .replace("&quot;", '"')
                    .replace("&apos;", "'")
                )
            else:
                name = "****"
            if len(name) >= 60:
                name = name[:57] + "..."
            repr_node = (
                airport_layer.dicosmn[osmid]
                if osmtype == "n"
                else tuple(
                    numpy.mean(
                        numpy.array(
                            [
                                airport_layer.dicosmn[nodeid]
                                for nodeid in airport_layer.dicosmw[osmid]
                            ]
                        ),
                        axis=0,
                    )
                )
                if osmtype == "w"
                else tuple(
                    numpy.mean(
                        numpy.array(
                            [
                                airport_layer.dicosmn[nodeid]
                                for nodeid in airport_layer.dicosmr[osmid][
                                    "outer"
                                ][0]
                            ]
                        ),
                        axis=0,
                    )
                )
            )
            if not key:
                if name in dico_airports:
                    continue
                if name != "****":
                    key = name
                    dico_airports[key] = {"key_type": "name"}
                else:
                    key = repr_node
                    if key in dico_airports:
                        continue
                    dico_airports[key] = {"key_type": "repr_node"}
            dico_airports[key]["name"] = name
            dico_airports[key]["runway"] = []
            dico_airports[key]["runway_as_rel"] = []
            dico_airports[key]["taxiway"] = []
            dico_airports[key]["apron"] = []
            dico_airports[key]["hangar"] = []
            dico_airports[key]["repr_node"] = repr_node
            if "smoothing_pix" in airport_layer.dicosmtags[osmtype][osmid]:
                try:
                    dico_airports[key]["smoothing_pix"] = int(
                        airport_layer.dicosmtags[osmtype][osmid][
                            "smoothing_pix"
                        ]
                    )
                except ValueError:
                    pass
            try:
                dico_airports[key]["boundary"] = (
                    geometry.Polygon(
                        numpy.array(
                            [
                                airport_layer.dicosmn[nodeid]
                                for nodeid in airport_layer.dicosmw[osmid]
                            ]
                        )
                    )
                    if osmtype == "w"
                    else ops.unary_union(
                        [
                            geom
                            for geom in [
                                geometry.Polygon(
                                    numpy.array(
                                        [
                                            airport_layer.dicosmn[nodeid]
                                            for nodeid in nodelist
                                        ]
                                    )
                                )
                                for nodelist in airport_layer.dicosmr[osmid][
                                    "outer"
                                ]
                            ]
                        ]
                    )
                    if osmtype == "r"
                    else None
                )
                if (
                    dico_airports[key]["boundary"]
                    and not dico_airports[key]["boundary"].is_valid
                ):
                    UI.lvprint(
                        2,
                        "Airport ",
                        dico_airports[key],
                        "OSM boundary is an invalid polygon, boundary set to ",
                        "None.",
                    )
                    dico_airports[key]["boundary"] = None
            except Exception:
                UI.lvprint(
                    2,
                    "WARNING:  A presumably erroneous tag marked aerodrome ",
                    "was found and skipped close to the point",
                    repr_node,
                    ".\n          You might wish to check and correct it ",
                    "online in OSM.",
                )
                dico_airports.pop(key, None)

# The aeroway values of each surface type: a taxilane (the lane to the
# stands across an apron or between hangars) is levelled as a taxiway (#152).
SURFACE_AEROWAYS = {"runway": ("runway",), "taxiway": ("taxiway", "taxilane"),
                    "apron": ("apron",), "hangar": ("hangar",)}


################################################################################
def attach_surfaces_to_airports(airport_layer, dico_airports):
    # We link surfaces to airports (this information is not in OSM)
    for surface_type in ("runway", "taxiway", "apron", "hangar"):
        for wayid in (
            x
            for x in airport_layer.dicosmw
            if x in airport_layer.dicosmtags["w"]
            and "aeroway" in airport_layer.dicosmtags["w"][x]
            and (
                airport_layer.dicosmtags["w"][x]["aeroway"]
                in SURFACE_AEROWAYS[surface_type]
                or (
                    surface_type == "runway"
                    and is_airstrip_line(airport_layer, x)
                )
            )
        ):
            linestring = geometry.LineString(
                numpy.array(
                    [
                        airport_layer.dicosmn[nodeid]
                        for nodeid in airport_layer.dicosmw[wayid]
                    ]
                )
            )
            found_apt = False
            for airport in (
                x for x in dico_airports if dico_airports[x]["boundary"]
            ):
                if linestring.intersects(dico_airports[airport]["boundary"]):
                    dico_airports[airport][surface_type].append(wayid)
                    found_apt = True
                    break
            if found_apt:
                continue
            closest_dist = 99999
            closest_apt = None
            pt_check = tuple(
                numpy.mean(
                    numpy.array(
                        [
                            airport_layer.dicosmn[nodeid]
                            for nodeid in airport_layer.dicosmw[wayid]
                        ]
                    ),
                    axis=0,
                )
            )
            for airport in dico_airports:
                dist = GEO.dist(pt_check, dico_airports[airport]["repr_node"])
                if dist < closest_dist:
                    closest_dist = dist
                    closest_apt = airport
            if closest_apt and closest_dist < 3500:
                dico_airports[closest_apt][surface_type].append(wayid)
            else:
                key = _add_far_airport(
                    dico_airports,
                    airport_layer.dicosmtags["w"][wayid].get("name"),
                    pt_check,
                )
                dico_airports[key][surface_type].append(wayid)
    for relid in (
        x
        for x in airport_layer.dicosmr
        if x in airport_layer.dicosmtags["r"]
        and "aeroway" in airport_layer.dicosmtags["r"][x]
        and airport_layer.dicosmtags["r"][x]["aeroway"] == "runway"
    ):
        linestring = geometry.LineString(
            numpy.array(
                [
                    airport_layer.dicosmn[nodeid]
                    for nodeid in airport_layer.dicosmr[relid]["outer"][0]
                ]
            )
        )
        found_apt = False
        for airport in (
            x for x in dico_airports if dico_airports[x]["boundary"]
        ):
            if linestring.intersects(dico_airports[airport]["boundary"]):
                dico_airports[airport]["runway_as_rel"].append(relid)
                found_apt = True
                break
        if found_apt:
            continue
        closest_dist = 99999
        closest_apt = None
        pt_check = tuple(
            numpy.mean(
                numpy.array(
                    [
                        airport_layer.dicosmn[nodeid]
                        for nodeid in airport_layer.dicosmr[relid]["outer"][0]
                    ]
                ),
                axis=0,
            )
        )
        for airport in dico_airports:
            dist = GEO.dist(pt_check, dico_airports[airport]["repr_node"])
            if dist < closest_dist:
                closest_dist = dist
                closest_apt = airport
        if closest_apt and closest_dist < 3500:
            dico_airports[closest_apt]["runway_as_rel"].append(relid)
        else:
            key = _add_far_airport(
                dico_airports,
                airport_layer.dicosmtags["r"][relid].get("name"),
                pt_check,
            )
            dico_airports[key]["runway_as_rel"].append(relid)
    return


################################################################################
def _add_far_airport(dico_airports, name, pt_check):
    """Key of a new airport entry for a runway far from all known airports.

    Keyed by the runway's name when it has one that is not a key yet, else
    by its representative point. A name that already was a key (two
    airstrips called "Airstrip", or a name equal to another one's ICAO
    code) used to replace that airport's entry, dropping its surfaces.
    """
    if name is not None and name not in dico_airports:
        key, key_type = name, "name"
    else:
        key, key_type = pt_check, "repr_node"
    dico_airports[key] = {
        "key_type": key_type,
        "repr_node": pt_check,
        "name": name if name is not None else "****",
        "runway": [],
        "runway_as_rel": [],
        "taxiway": [],
        "apron": [],
        "hangar": [],
        "boundary": None,
    }
    return key


################################################################################
def sort_and_reconstruct_runways(tile, airport_layer, dico_airports):
    # Runways in OSM are either encoded as linear features or as area 
    # features, and sometimes both for the same runway. Here we identify them 
    # and remove duplicates. Runways of linear type are also often split in OSM 
    # between multiple parts (displaced threshold etc), we also group them
    # together in this funcion.
    for airport in dico_airports:
        # Distinction between linear and area runways
        runways_as_area = (
            []
        )  # runways that are encoded in OSM as a polygon around their boundary
        runways_as_line = []  # runways that are encoded in OSM as a linestrings
        linear = (
            []
        )  
        # temporary list containing parts (displaced threshold, etc) of OSM 
        # runways as linestrings
        linear_width = (
            []
        )  
        # whenever the width tag appears for runways that are linear features, 
        # if not we'll try to guess the width from the length
        for wayid in dico_airports[airport]["runway"]:
            if (
                airport_layer.dicosmw[wayid][0]
                == airport_layer.dicosmw[wayid][-1]
            ):
                runway_pol = geometry.Polygon(
                    numpy.round(
                        numpy.array(
                            [
                                airport_layer.dicosmn[nodeid]
                                for nodeid in airport_layer.dicosmw[wayid]
                            ]
                        )
                        - numpy.array([tile.lon, tile.lat]),
                        7,
                    )
                )
                if not runway_pol.is_empty and runway_pol.is_valid:
                    if runway_pol.area < 1e-7:
                        # probably for aeromodelism only, we skip it.
                        continue
                    runway_pol_rect = VECT.min_bounding_rectangle(runway_pol)
                    if (
                        wayid not in airport_layer.dicosmtags["w"]
                        or "custom" not in airport_layer.dicosmtags["w"][wayid]
                    ):
                        discrep = runway_pol_rect.hausdorff_distance(runway_pol)
                        if discrep > 0.0008:
                            UI.logprint(
                                "Bad runway (geometry too far from a ",
                                "rectangle) close to",
                                airport,
                                "at",
                                dico_airports[airport]["repr_node"],
                            )
                            UI.vprint(
                                1,
                                "   !Bad runway (geometry too far from a ",
                                "rectangle) close to",
                                airport,
                                "at",
                                dico_airports[airport]["repr_node"],
                            )
                            UI.vprint(
                                1,
                                "   !You may correct it editing the file ",
                                FNAMES.osm_cached(
                                    tile.lat, tile.lon, "airports"
                                ),
                                "in JOSM.",
                            )
                            continue
                    rectangle = numpy.array(
                        VECT.min_bounding_rectangle(runway_pol).exterior.coords
                    )
                    if VECT.length_in_meters(
                        rectangle[0:2]
                    ) < VECT.length_in_meters(rectangle[1:3]):
                        runway_start = (rectangle[0] + rectangle[1]) / 2
                        runway_end = (rectangle[2] + rectangle[3]) / 2
                        runway_width = VECT.length_in_meters(rectangle[0:2])
                    else:
                        runway_start = (rectangle[1] + rectangle[2]) / 2
                        runway_end = (rectangle[0] + rectangle[3]) / 2
                        runway_width = VECT.length_in_meters(rectangle[1:3])
                    runways_as_area.append(
                        (runway_pol, runway_start, runway_end, runway_width)
                    )
                else:
                    UI.logprint(
                        "Bad runway (geometry invalid or going back over ",
                        "itself) close to",
                        airport,
                        "at",
                        dico_airports[airport]["repr_node"],
                    )
                    UI.vprint(
                        1,
                        "   !Bad runway (geometry invalid or going back over ",
                        "itself) close to",
                        airport,
                        "at",
                        dico_airports[airport]["repr_node"],
                    )
                    UI.vprint(
                        1,
                        "   !You may correct it editing the file ",
                        FNAMES.osm_cached(tile.lat, tile.lon, "airports"),
                        "in JOSM.",
                    )
                    continue
            else:
                linear.append(airport_layer.dicosmw[wayid])
                try:
                    linear_width.append(
                        float(airport_layer.dicosmtags["w"][wayid]["width"])
                    )
                except (KeyError, ValueError):
                    linear_width.append(
                        0
                    )  
                    # 0 is just a mark for non existing data, a fictive length 
                    # will be given later based on the runway length
        for relid in dico_airports[airport]["runway_as_rel"]:
            runway_pol = geometry.Polygon(
                numpy.round(
                    numpy.array(
                        [
                            airport_layer.dicosmn[nodeid]
                            for nodeid in airport_layer.dicosmr[relid]["outer"][
                                0
                            ]
                        ]
                    )
                    - numpy.array([tile.lon, tile.lat]),
                    7,
                )
            )
            if not runway_pol.is_empty and runway_pol.is_valid:
                if runway_pol.area < 1e-7:
                    # probably for aeromodelism only, we skip it.
                    continue
                runway_pol_rect = VECT.min_bounding_rectangle(runway_pol)
                if (
                    relid not in airport_layer.dicosmtags["r"]
                    or "custom" not in airport_layer.dicosmtags["r"][relid]
                ):
                    discrep = runway_pol_rect.hausdorff_distance(runway_pol)
                    if discrep > 0.0008:
                        UI.logprint(
                            "Bad runway (geometry too far from a rectangle) ",
                            "close to",
                            airport,
                            "at",
                            dico_airports[airport]["repr_node"],
                        )
                        UI.vprint(
                            1,
                            "   !Bad runway (geometry too far from a ",
                            "rectangle) close to",
                            airport,
                            "at",
                            dico_airports[airport]["repr_node"],
                        )
                        UI.vprint(
                            1,
                            "   !You may correct it editing the file ",
                            FNAMES.osm_cached(tile.lat, tile.lon, "airports"),
                            "in JOSM.",
                        )
                        continue
                rectangle = numpy.array(
                    VECT.min_bounding_rectangle(runway_pol).exterior.coords
                )
                if VECT.length_in_meters(
                    rectangle[0:2]
                ) < VECT.length_in_meters(rectangle[1:3]):
                    runway_start = (rectangle[0] + rectangle[1]) / 2
                    runway_end = (rectangle[2] + rectangle[3]) / 2
                    runway_width = VECT.length_in_meters(rectangle[0:2])
                else:
                    runway_start = (rectangle[1] + rectangle[2]) / 2
                    runway_end = (rectangle[0] + rectangle[3]) / 2
                    runway_width = VECT.length_in_meters(rectangle[1:3])
                runways_as_area.append(
                    (runway_pol, runway_start, runway_end, runway_width)
                )
            else:
                UI.logprint(
                    "Bad runway (geometry invalid or going back over itself) ",
                    "close to",
                    airport,
                    "at",
                    dico_airports[airport]["repr_node"],
                )
                UI.vprint(
                    1,
                    "   !Bad runway (geometry invalid or going back over ",
                    "itself) close to",
                    airport,
                    "at",
                    dico_airports[airport]["repr_node"],
                )
                UI.vprint(
                    1,
                    "   !You may correct it editing the file ",
                    FNAMES.osm_cached(tile.lat, tile.lon, "airports"),
                    "in JOSM.",
                )
                continue
        ## Line merge runway parts defined as linear features
        runway_parts_are_grouped = False
        while not runway_parts_are_grouped:
            runway_parts_are_grouped = True
            for i in range(len(linear) - 1):
                dir_i = numpy.arctan2(
                    *(
                        numpy.array(airport_layer.dicosmn[linear[i][-1]])
                        - numpy.array(airport_layer.dicosmn[linear[i][0]])
                    )
                )
                for j in range(i + 1, len(linear)):
                    dir_j = numpy.arctan2(
                        *(
                            numpy.array(airport_layer.dicosmn[linear[j][-1]])
                            - numpy.array(airport_layer.dicosmn[linear[j][0]])
                        )
                    )
                    # Some different runways may share a common end-point in 
                    # OSM, in this case we don't want to group them into a 
                    # single one
                    if (
                        not numpy.min(
                            numpy.abs(
                                numpy.array([-2 * pi, -pi, 0, pi, 2 * pi])
                                - (dir_i - dir_j)
                            )
                        )
                        < 0.2
                    ):
                        continue
                    if linear[i][-1] == linear[j][0]:
                        linear = [
                            linear[k]
                            for k in range(len(linear))
                            if k not in (i, j)
                        ] + [linear[i] + linear[j][1:]]
                        linear_width = [
                            linear_width[k]
                            for k in range(len(linear_width))
                            if k not in (i, j)
                        ] + [max(linear_width[i], linear_width[j])]
                        runway_parts_are_grouped = False
                        break
                    elif linear[i][-1] == linear[j][-1]:
                        linear = [
                            linear[k]
                            for k in range(len(linear))
                            if k not in (i, j)
                        ] + [linear[i] + linear[j][-2::-1]]
                        linear_width = [
                            linear_width[k]
                            for k in range(len(linear_width))
                            if k not in (i, j)
                        ] + [max(linear_width[i], linear_width[j])]
                        runway_parts_are_grouped = False
                        break
                    elif linear[i][0] == linear[j][0]:
                        linear = [
                            linear[k]
                            for k in range(len(linear))
                            if k not in (i, j)
                        ] + [linear[i][-1::-1] + linear[j][1:]]
                        linear_width = [
                            linear_width[k]
                            for k in range(len(linear_width))
                            if k not in (i, j)
                        ] + [max(linear_width[i], linear_width[j])]
                        runway_parts_are_grouped = False
                        break
                    elif linear[i][0] == linear[j][-1]:
                        linear = [
                            linear[k]
                            for k in range(len(linear))
                            if k not in (i, j)
                        ] + [linear[j] + linear[i][1:]]
                        linear_width = [
                            linear_width[k]
                            for k in range(len(linear_width))
                            if k not in (i, j)
                        ] + [max(linear_width[i], linear_width[j])]
                        runway_parts_are_grouped = False
                        break
                if not runway_parts_are_grouped:
                    break
        # Grow linear runways into rectangle ones and check wether they are 
        # duplicates of existing area ones, in which case they are skipped
        for (nodeid_list, width) in zip(linear, linear_width):
            runway_start = airport_layer.dicosmn[nodeid_list[0]]
            runway_end = airport_layer.dicosmn[nodeid_list[-1]]
            runway_length = GEO.dist(runway_start, runway_end)
            runway_start = numpy.round(
                numpy.array(runway_start) - numpy.array([tile.lon, tile.lat]), 7
            )
            runway_end = numpy.round(
                numpy.array(runway_end) - numpy.array([tile.lon, tile.lat]), 7
            )
            if width:
                width += 10
            else:
                width = 30 + runway_length // 1000
            pol = geometry.Polygon(
                VECT.buffer_simple_way(
                    numpy.vstack((runway_start, runway_end)), width
                )
            )
            keep_this = True
            i = 0
            for pol2 in runways_as_area:
                if (pol2[0].intersection(pol)).area > 0.6 * min(
                    pol.area, pol2[0].area
                ):
                    # update area one with start end and width from linear one
                    runways_as_area[i] = (
                        pol2[0],
                        runway_start,
                        runway_end,
                        width,
                    )
                    # and then skip the linear one
                    keep_this = False
                    break
                i += 1
            if keep_this:
                runways_as_line.append((pol, runway_start, runway_end, width))
        ##  Save (overwrite) this into the dico_airport runway dictionnary
        runway_area = VECT.ensure_MultiPolygon(
            ops.unary_union(
                [item[0] for item in runways_as_area + runways_as_line]
            )
        )
        dico_airports[airport]["runway"] = (
            runway_area,
            runways_as_area,
            runways_as_line,
        )
    return

################################################################################
def discard_unwanted_airports(tile, dico_airports):
    # A bit of cleaning (aeromodelism, helipads, should be removed here)
    for airport in list(dico_airports.keys()):
        apt = dico_airports[airport]
        # if apt['key_type'] in ('icao','iata','local_ref'): continue
        if apt["boundary"]:
            if apt["boundary"].area < 5000 * GEO.m_to_lat * GEO.m_to_lon(
                tile.lat
            ):
                # too small, skip it
                dico_airports.pop(airport, None)
            continue
        if apt["runway"][0].area < 2500 * GEO.m_to_lat * GEO.m_to_lon(tile.lat):
            # too small, skip it
            dico_airports.pop(airport, None)
            continue

################################################################################
def build_hangar_areas(tile, airport_layer, dico_airports):
    for airport in dico_airports:
        wayid_list = dico_airports[airport]["hangar"]
        hangars = []
        for wayid in wayid_list:
            try:
                pol = geometry.Polygon(
                    numpy.round(
                        numpy.array(
                            [
                                airport_layer.dicosmn[nodeid]
                                for nodeid in airport_layer.dicosmw[wayid]
                            ]
                        )
                        - numpy.array([[tile.lon, tile.lat]]),
                        7,
                    )
                )
                if not pol.is_valid:
                    continue
            except Exception:
                UI.vprint(
                    2,
                    "Unable to turn hangar area to polygon, close to",
                    airport_layer.dicosmn[airport_layer.dicosmw[wayid][0]],
                )
                continue
            hangars.append(pol)
        hangars = VECT.ensure_MultiPolygon(
            VECT.improved_buffer(ops.unary_union(hangars), 2, 1, 0.5)
        )
        dico_airports[airport]["hangar"] = hangars

################################################################################
def build_apron_areas(tile, airport_layer, dico_airports):
    for airport in dico_airports:
        wayid_list = dico_airports[airport]["apron"]
        aprons = []
        for wayid in wayid_list:
            try:
                pol = geometry.Polygon(
                    numpy.round(
                        numpy.array(
                            [
                                airport_layer.dicosmn[nodeid]
                                for nodeid in airport_layer.dicosmw[wayid]
                            ]
                        )
                        - numpy.array([[tile.lon, tile.lat]]),
                        7,
                    )
                )
                if not pol.is_valid:
                    UI.vprint(
                        2,
                        "Unable to turn apron area to polygon, close to",
                        airport_layer.dicosmn[airport_layer.dicosmw[wayid][0]],
                    )
                    continue
            except Exception:
                UI.vprint(
                    2,
                    "Unable to turn apron area to polygon, close to",
                    airport_layer.dicosmn[airport_layer.dicosmw[wayid][0]],
                )
                continue
            aprons.append(pol)
        aprons = VECT.ensure_MultiPolygon(ops.unary_union(aprons))
        dico_airports[airport]["apron"] = (
            aprons,
            dico_airports[airport]["apron"],
        )
    return

################################################################################
def build_taxiway_areas(tile, airport_layer, dico_airports):
    for airport in dico_airports:
        wayid_list = dico_airports[airport]["taxiway"]
        taxiways = geometry.MultiLineString(
            [
                geometry.LineString(
                    numpy.round(
                        numpy.array(
                            [
                                airport_layer.dicosmn[nodeid]
                                for nodeid in airport_layer.dicosmw[wayid]
                            ]
                        )
                        - numpy.array([[tile.lon, tile.lat]]),
                        7,
                    )
                )
                for wayid in wayid_list
            ]
        )
        taxiways = VECT.ensure_MultiPolygon(
            VECT.improved_buffer(taxiways, 15, 3, 0.5)
        )
        dico_airports[airport]["taxiway"] = (
            taxiways,
            dico_airports[airport]["taxiway"],
        )
    return

################################################################################
def update_airport_boundaries(tile, dico_airports):
    for airport in dico_airports:
        apt = dico_airports[airport]
        boundary = ops.unary_union(
            [
                apt["taxiway"][0],
                apt["apron"][0],
                apt["hangar"],
                apt["runway"][0],
            ]
        )
        if apt["boundary"]:
            apt["boundary"] = VECT.ensure_MultiPolygon(
                ops.unary_union(
                    [
                        affinity.translate(
                            apt["boundary"], -tile.lon, -tile.lat
                        ),
                        boundary,
                    ]
                )
                .buffer(0)
                .simplify(0.00001)
            )
        else:
            apt["boundary"] = VECT.ensure_MultiPolygon(
                boundary.buffer(0).simplify(0.00001)
            )
    # pickle dico_airports for later use in Step 2 (apt_curv_tol) and Step 3 
    # (cover_airports_with_high_res)
    # Atomic: a cut file made steps 2 and 3 go on without airports, so
    # step 3 dropped the ZL18 airport covers with only a WARNING (#165).
    def write(path):
        with open(path, "wb") as outf:
            pickle.dump(dico_airports, outf)
    try:
        FNAMES.write_atomic(FNAMES.apt_file(tile), write)
    except (OSError, pickle.PicklingError):
        UI.lvprint(
            1,
            "WARNING: Could not save airport info to file",
            FNAMES.apt_file(tile),
        )
    return

################################################################################
def list_airports_and_runways(dico_airports):
    # Sorting for easier reading of the output
    airport_list = (
        sorted(
            [x for x in dico_airports if dico_airports[x]["key_type"] == "icao"]
        )
        + sorted(
            [x for x in dico_airports if dico_airports[x]["key_type"] == "iata"]
        )
        + sorted(
            [
                x
                for x in dico_airports
                if dico_airports[x]["key_type"] == "local_ref"
            ]
        )
        + sorted(
            [x for x in dico_airports if dico_airports[x]["key_type"] == "name"]
        )
        + sorted(
            [
                x
                for x in dico_airports
                if dico_airports[x]["key_type"] == "repr_node"
            ]
        )
    )
    for airport in airport_list:
        l = len(dico_airports[airport]["runway"][1]) + len(
            dico_airports[airport]["runway"][2]
        )
        runway_str = (
            str(l) + (" runways," if l > 1 else " runway ,")
            if l
            else "boundary ,"
        )
        if dico_airports[airport]["key_type"] in ("icao", "iata", "local_ref"):
            UI.vprint(
                1,
                "  ",
                "{:6s}".format(airport),
                "{:60s}".format(dico_airports[airport]["name"]),
                runway_str,
                "lat=",
                "{:.2f}".format(dico_airports[airport]["repr_node"][1]) + ",",
                "lon=",
                "{:.2f}".format(dico_airports[airport]["repr_node"][0]),
            )
        else:
            UI.vprint(
                1,
                "  ",
                "{:6s}".format("****"),
                "{:60s}".format(dico_airports[airport]["name"]),
                runway_str,
                "lat=",
                "{:.2f}".format(dico_airports[airport]["repr_node"][1]) + ",",
                "lon=",
                "{:.2f}".format(dico_airports[airport]["repr_node"][0]),
            )
    return

################################################################################
def build_airport_array(tile, dico_airports):
    airport_array = numpy.zeros((1001, 1001), dtype=bool)
    for airport in dico_airports:
        (xmin, ymin, xmax, ymax) = dico_airports[airport]["boundary"].bounds
        x_shift = 1500 * GEO.m_to_lon(tile.lat)
        y_shift = 1500 * GEO.m_to_lat
        colmin = max(round((xmin - x_shift) * 1000), 0)
        colmax = min(round((xmax + x_shift) * 1000), 1000)
        rowmax = min(round(((1 - ymin) + y_shift) * 1000), 1000)
        rowmin = max(round(((1 - ymax) - y_shift) * 1000), 0)
        airport_array[rowmin : rowmax + 1, colmin : colmax + 1] = True
    return airport_array

################################################################################
def smooth_raster_over_airports(tile, dico_airports, preserve_boundary=True):
    """Smooths tile.dem over the airports; returns the DEM as it was before,
    for the runway fits (tile.dem itself when nothing is smoothed).

    Runways are fitted to the data as read (#166): the smoothing (8 px, some
    240 m at 1") turns a building's spike, which the robust fit rejects,
    into a broad bump that it cannot reject and that looks like terrain to
    its noise test. YSSY 07/25 got a 9 m V from the terminals that way.
    """
    max_pix = tile.apt_smoothing_pix
    for airport in dico_airports:
        if "smoothing_pix" in dico_airports[airport]:
            try:
                max_pix = max(
                    int(dico_airports[airport]["smoothing_pix"]), max_pix
                )
            except ValueError:
                pass
    if not max_pix:
        tile.dem.write_to_file(FNAMES.alt_file(tile))
        return tile.dem
    unsmoothed = tile.dem.snapshot() if dico_airports else tile.dem
    if preserve_boundary:
        before = numpy.array(tile.dem.alt_dem)
    x0 = tile.dem.x0
    x1 = tile.dem.x1
    y0 = tile.dem.y0
    y1 = tile.dem.y1
    # The DEM has nxdem samples from x0 to x1 inclusive, so nxdem - 1
    # intervals (as in DEM.alt_vec): dividing by nxdem put the smoothed
    # area up to one sample east/south of the airport.
    xstep = (x1 - x0) / (tile.dem.nxdem - 1)
    ystep = (y1 - y0) / (tile.dem.nydem - 1)
    upscale = max(
        ceil(ystep * GEO.lat_to_m / 10), 1
    )  # target 10m of pixel size at most to avoiding aliasing
    for airport in dico_airports:
        try:
            pix = (
                int(dico_airports[airport]["smoothing_pix"])
                if "smoothing_pix" in dico_airports[airport]
                else tile.apt_smoothing_pix
            )
        except ValueError:
            pix = tile.apt_smoothing_pix
        if not pix:
            continue
        (xmin, ymin, xmax, ymax) = dico_airports[airport]["boundary"].bounds
        colmin = max(floor((xmin - x0) / xstep) - pix, 0)
        colmax = min(ceil((xmax - x0) / xstep) + pix, tile.dem.nxdem - 1)
        rowmin = max(floor((y1 - ymax) / ystep) - pix, 0)
        rowmax = min(ceil((y1 - ymin) / ystep) + pix, tile.dem.nydem - 1)
        if colmin >= colmax or rowmin >= rowmax:
            continue
        X0 = x0 + colmin * xstep
        Y1 = y1 - rowmin * ystep
        airport_im = Image.new(
            "L",
            (upscale * (colmax - colmin + 1), upscale * (rowmax - rowmin + 1)),
        )
        airport_draw = ImageDraw.Draw(airport_im)
        full_area = VECT.ensure_MultiPolygon(
            ops.unary_union(
                [
                    dico_airports[airport]["boundary"],
                    dico_airports[airport]["runway"][0],
                    dico_airports[airport]["hangar"],
                    dico_airports[airport]["taxiway"][0],
                    dico_airports[airport]["apron"][0],
                ]
            )
        )
        for polygon in full_area.geoms:
            exterior_pol_pix = [
                (
                    round(upscale * (X - X0) / xstep),
                    round(upscale * (Y1 - Y) / ystep),
                )
                for (X, Y) in polygon.exterior.coords
            ]
            airport_draw.polygon(exterior_pol_pix, fill="white")
            for inner_ring in polygon.interiors:
                interior_pol_pix = [
                    (
                        round(upscale * (X - X0) / xstep),
                        round(upscale * (Y1 - Y) / ystep),
                    )
                    for (X, Y) in inner_ring.coords
                ]
                airport_draw.polygon(interior_pol_pix, fill="black")
        airport_im = airport_im.resize(
            (colmax - colmin + 1, rowmax - rowmin + 1), Image.Resampling.BICUBIC
        )
        tile.dem.alt_dem[
            rowmin : rowmax + 1, colmin : colmax + 1
        ] = DEM.smoothen(
            tile.dem.alt_dem[rowmin : rowmax + 1, colmin : colmax + 1],
            pix,
            airport_im,
            preserve_boundary=False,
        )
    if preserve_boundary:
        tile.dem.alt_dem[...] = keep_tile_edge(
            before, tile.dem.alt_dem, max_pix, x0, x1, y0, y1)
    tile.dem.write_to_file(FNAMES.alt_file(tile))
    return unsmoothed

def keep_tile_edge(before, after, pix, x0, x1, y0, y1):
    """after (the smoothed elevation) blended back to before over pix
    samples inside the tile's edge, and before beyond it. The ramp used to
    start at the array's edge: for a raster with a margin (Viewfinder's 36
    samples of the neighbours) the tile's own edge line was smoothed where
    an airport lies on it, and differed from the neighbour's by up to 2.4
    m (review 2026-12-23 step 1, V4; #262). For a raster that ends on the
    tile's edge (Best, ArcticDEM) the result is as before. Rows run north
    to south (row 0 at y1)."""
    (ny, nx) = before.shape
    cols = numpy.arange(nx) * (x1 - x0) / (nx - 1) + x0
    rows = y1 - numpy.arange(ny) * (y1 - y0) / (ny - 1)
    xstep = (x1 - x0) / (nx - 1)
    ystep = (y1 - y0) / (ny - 1)
    # distance in samples to the nearer tile edge, negative outside
    d_c = numpy.minimum(cols - 0.0, 1.0 - cols) / xstep
    d_r = numpy.minimum(rows - 0.0, 1.0 - rows) / ystep
    w_c = numpy.clip(numpy.round(d_c, 6) / pix, 0, 1)
    w_r = numpy.clip(numpy.round(d_r, 6) / pix, 0, 1)
    w = w_r[:, None] * w_c[None, :]
    return w * after + (1 - w) * before


################################################################################
# Width of the ramp from a runway's profile back to the elevation data
# around it (#166), as the flatten ramp of O4_XP_Airports.
RUNWAY_RAMP_M = 100.0
# No ramp at the tile edge (as VECT.weighted_alt), but for the runways both
# tiles have (border_runways): the neighbour tile's edge has the data,
# unramped.
RUNWAY_RAMP_EDGE = 0.0003


################################################################################
class _RunwayElevation:
    """The elevation a border runway is fitted to: DEM.AreaAltitudes, with
    the coarser sample spacing of the tiles it lies in, as both tiles must
    judge its shape alike (VECT.runway_profile_fit)."""

    def __init__(self, alt_at, line):
        self.alt_vec = alt_at
        self.step_deg = max(
            [getattr(d, "step_deg", 0) or 0 for d in alt_at.dems_over(line)],
            default=0)


def _crossed_edges(start, end):
    """The neighbours, as (i, j) steps east and north, whose edge with this
    tile the centerline crosses."""
    line = geometry.LineString([start, end])
    edges = {(-1, 0): ((0, 0), (0, 1)), (1, 0): ((1, 0), (1, 1)),
             (0, -1): ((0, 0), (1, 0)), (0, 1): ((0, 1), (1, 1))}
    return [step for (step, ends) in edges.items()
            if line.crosses(geometry.LineString(ends))]


def _same_runway(a, b):
    """Whether two (start, end, width) are one runway, or two pieces of
    it: on one line, and overlapping. The same answer for (b, a)."""
    m = numpy.array([VECT.scalx * GEO.lat_to_m, GEO.lat_to_m])
    (la, lb) = (geometry.LineString(numpy.array(r[:2]) * m) for r in (a, b))
    if min(la.length, lb.length) < 1:
        return False
    for (one, other) in ((la, lb), (lb, la)):
        (p, q) = (numpy.array(c) for c in one.coords)
        u = (q - p) / one.length
        off = [numpy.array(c) - p for c in other.coords]
        # half a width aside: the parallel runway next to it is another
        if max(abs(v[0] * u[1] - v[1] * u[0]) for v in off) > max(
                a[2], b[2]) / 2:
            return False
        along = sorted(float(v @ u) for v in off)
        if along[0] >= one.length or along[1] <= 0:
            return False
    return True


def _neighbour_runways(tile, i, j):
    """The runways (start, end, width) tile (lat + j, lon + i) makes of its
    own OSM airports, in this tile's coordinates; None without its layer."""
    import O4_Airport_Cover as COVER  # it imports this module's users
    lon = (tile.lon + i + 180) % 360 - 180
    layer = COVER._tile_layer(tile.lat + j, lon)
    if layer is None:
        return None
    there = SimpleNamespace(lat=tile.lat + j, lon=lon)
    dico = {}
    discover_airport_names(layer, dico)
    attach_surfaces_to_airports(layer, dico)
    sort_and_reconstruct_runways(there, layer, dico)
    discard_unwanted_airports(there, dico)
    shift = numpy.array([i, j])
    return [(numpy.array(start) + shift, numpy.array(end) + shift, width)
            for apt in dico.values()
            for (_, start, end, width) in apt["runway"][1] + apt["runway"][2]]


def border_runways(tile, dico_airports, is_built, alt_at):
    """{(airport, n): (start, end, width, elevation)} for the runways that
    cross the border into built tiles which have them too: the same centerline
    and the same elevation in both tiles, so they are fitted to the same
    profile and can keep it on the border (#289).

    n counts the airport's runways as encode_runways_taxiways_and_aprons
    does. Each tile knows an OSM runway's pieces only where they reach its
    own map data (Salzburg, Anchorage): the centerline then runs between the
    outermost ends either tile has. A runway a built neighbour does not have
    is left out: it goes back to the elevation data on the border.
    is_built(lat, lon); alt_at: DEM.AreaAltitudes, NaN where nothing is
    built."""
    out = {}
    known = {}
    for (airport, apt) in dico_airports.items():
        for (n, (_, start, end, width)) in enumerate(
                apt["runway"][1] + apt["runway"][2]):
            steps = [(i, j) for (i, j) in _crossed_edges(start, end)
                     if is_built(tile.lat + j, tile.lon + i)]
            if not steps:
                continue
            pieces = [(numpy.array(start), numpy.array(end), width)]
            for step in steps:
                if step not in known:
                    known[step] = _neighbour_runways(tile, *step)
                same = [r for r in known[step] or []
                        if _same_runway(pieces[0], r)]
                if not same:
                    pieces = []
                    break
                pieces += same
            if not pieces:
                UI.vprint(1, "   Runway of", airport, "across the tile's",
                          "border is not in the neighbour's map data: it",
                          "meets the elevation data there.")
                continue
            ends = [p for (a, b, _) in pieces for p in (a, b)]
            (a, b) = max(
                ((p, q) for p in ends for q in ends),
                key=lambda pq: float(numpy.hypot(
                    (pq[0][0] - pq[1][0]) * VECT.scalx,
                    pq[0][1] - pq[1][1])))
            # one direction in both tiles
            (a, b) = sorted((numpy.round(a, 7), numpy.round(b, 7)),
                            key=lambda p: (p[0], p[1]))
            out[(airport, n)] = (
                a, b, max(p[2] for p in pieces),
                _RunwayElevation(alt_at, geometry.LineString([a, b])))
    if out:
        UI.vprint(1, f"   {len(out)} runway(s) across the tile's border get "
                  "the neighbour's profile.")
    return out


def ramp_dem_to_runways(dem, profiles, width_m=RUNWAY_RAMP_M, shared=()):
    """Blend the elevation samples around runways to their profiles: the
    profile inside each runway, back to the data within width_m of its sides
    and ends (smoothstep). profiles: (start, end, width_m, polyfit) in tile
    coordinates, polyfit a VECT.runway_profile_fit profile (abscissa 0..1
    from start to end). Where ramps overlap (crossing runways), their
    heights are averaged by weight. dem.alt_dem is changed in place; returns
    the samples changed. shared: the indices of the profiles the neighbour
    tile has too (border_runways), ramped on the tile's edge as well (#289).

    Without it the runway's edges carried the steps: the profile no longer
    follows the data's humps, and the terrain around still did (YSSY 16R:
    3.7 m down within 20 m at the threshold)."""
    if not profiles:
        return 0
    alt = dem.alt_dem
    (ny, nx) = alt.shape
    xstep = (dem.x1 - dem.x0) / (nx - 1)
    ystep = (dem.y1 - dem.y0) / (ny - 1)
    mx = VECT.scalx * GEO.lat_to_m
    my = GEO.lat_to_m
    windows = []
    for (n, (start, end, width, polyfit)) in enumerate(profiles):
        reach = width / 2 + width_m
        (xs, ys) = zip(start, end)
        c0 = max(floor((min(xs) - reach / mx - dem.x0) / xstep), 0)
        c1 = min(ceil((max(xs) + reach / mx - dem.x0) / xstep), nx - 1)
        r0 = max(floor((dem.y1 - max(ys) - reach / my) / ystep), 0)
        r1 = min(ceil((dem.y1 - min(ys) + reach / my) / ystep), ny - 1)
        if c0 <= c1 and r0 <= r1:
            windows.append((r0, r1, c0, c1, start, end, width, polyfit,
                            n in shared))
    if not windows:
        return 0
    r0 = min(w[0] for w in windows)
    r1 = max(w[1] for w in windows)
    c0 = min(w[2] for w in windows)
    c1 = max(w[3] for w in windows)
    (X, Y) = numpy.meshgrid(dem.x0 + numpy.arange(c0, c1 + 1) * xstep,
                            dem.y1 - numpy.arange(r0, r1 + 1) * ystep)
    num = numpy.zeros(X.shape)
    den = numpy.zeros(X.shape)
    top = numpy.zeros(X.shape)
    edge = numpy.clip(numpy.minimum(numpy.minimum(X, 1 - X),
                                    numpy.minimum(Y, 1 - Y))
                      / RUNWAY_RAMP_EDGE, 0, 1)
    for (_, _, _, _, start, end, width, polyfit, both) in windows:
        p0 = numpy.array([start[0] * mx, start[1] * my])
        along = numpy.array([end[0] * mx, end[1] * my]) - p0
        length = float(numpy.hypot(*along))
        if length < 1:
            continue
        along /= length
        (dx, dy) = (X * mx - p0[0], Y * my - p0[1])
        t = dx * along[0] + dy * along[1]
        side = numpy.abs(dx * along[1] - dy * along[0])
        dist = numpy.hypot(numpy.maximum(side - width / 2, 0),
                           numpy.maximum(numpy.maximum(-t, t - length), 0))
        u = numpy.clip(1 - dist / width_m, 0, 1)
        w = u * u * (3 - 2 * u)
        if not both:
            w = w * edge
        z = VECT.profile_alt(polyfit, numpy.clip(t / length, 0, 1))
        num += w * z
        den += w
        top = numpy.maximum(top, w)
    near = top > 0
    window = alt[r0:r1 + 1, c0:c1 + 1]  # a view: written in place
    target = num[near] / den[near]
    window[near] = top[near] * target + (1 - top[near]) * window[near]
    return int(near.sum())


################################################################################
def encode_runways_taxiways_and_aprons(
    tile, airport_layer, dico_airports, vector_map, patches_list, fit_dem=None,
    border=None,
):
    # fit_dem: the DEM the runway profiles are fitted to, unsmoothed (see
    # smooth_raster_over_airports); tile.dem when not given
    # border: the runways the neighbour tile has too (border_runways)
    border = border or {}
    if fit_dem is None:
        fit_dem = tile.dem
    seeds = {"RUNWAY": [], "TAXIWAY": [], "APRON": []}
    total_rwy = 0
    total_taxi = 0
    profiles = []
    n_profiles = 0
    ramped = 0
    for airport in dico_airports:
        if airport in patches_list:
            continue
        apt = dico_airports[airport]
        total_rwy += len(apt["runway"][1] + apt["runway"][2])
        total_taxi += len(apt["taxiway"][1])
        # First build the altitude generator function : that is a number of 
        # least square polynomial approximations of altitudes along ways 
        # (runways, taxiways, etc). These will be used later approriately 
        # weighted all together in order to give altitudes to any node in a 
        # runway or taxiway (this weighting is highly important to avoid 
        # steppint effects close to intersections)
        alt_idx = index.Index()
        alt_dico = {}
        id = 0
        shared = set()
        for (runway_pol, runway_start, runway_end, runway_width) in (
            apt["runway"][1] + apt["runway"][2]
        ):
            runway_dem = fit_dem
            if (airport, id) in border:
                (runway_start, runway_end, runway_width, runway_dem) = border[
                    (airport, id)]
                shared.add(id)
            center_way = numpy.vstack((runway_start, runway_end))
            runway_length = VECT.length_in_meters(center_way)
            steps = int(max(runway_chunks, runway_length // 7))
            # Straight or one gentle vertical curve, not the DEM's humps
            # (#166).
            (linestring, polyfit) = VECT.runway_profile_fit(
                center_way, steps, runway_dem
            )
            alt_idx.insert(id, linestring.bounds)
            alt_dico[id] = (linestring, polyfit, runway_width)
            profiles.append((runway_start, runway_end, runway_width, polyfit))
            id += 1
        runway_ids = set(range(id))
        # The terrain around meets the runway; before the taxiway fits, so
        # they meet it too (#166)
        ramped += ramp_dem_to_runways(tile.dem, profiles[n_profiles:],
                                      shared=shared)
        n_profiles = len(profiles)
        for wayid in apt["taxiway"][1]:
            taxiway = numpy.array(
                [
                    airport_layer.dicosmn[nodeid]
                    for nodeid in airport_layer.dicosmw[wayid]
                ]
            ) - numpy.array([[tile.lon, tile.lat]])
            taxiway_length = VECT.length_in_meters(taxiway)
            steps = int(max(runway_chunks, taxiway_length // 7))
            (linestring, polyfit) = VECT.least_square_fit_altitude_along_way(
                taxiway, steps, tile.dem
            )
            # (linestring,polyfit)=VECT.spline_fit_altitude_along_way(
            # taxiway,steps,tile.dem)
            alt_idx.insert(id, linestring.bounds)
            alt_dico[id] = (linestring, polyfit, 15)
            id += 1
        # Now that alt_gen is filled, we may proceed to encoding
        pols = (
            []
        )  
        # Keep track of encoded pols to later plant seeds inside crossings etc
        ## First runways
        # (A block for runways as lines, disabled upstream with `in []`,
        # was removed: it could not have worked with shapely 2 either,
        # numpy.array(LineString) is no coordinate array there, #94.)
        # Next runways as area
        for (runway_pol, runway_start, runway_end, runway_width) in (
            apt["runway"][1] + apt["runway"][2]
        ):
            runway_length = VECT.length_in_meters(
                numpy.vstack((runway_start, runway_end))
            )
            refine_size = max(runway_length // runway_chunks, chunk_min_size)
            way = VECT.refine_way(
                numpy.vstack((runway_start, runway_end)), refine_size
            )
            way_r = VECT.shift_way(way, runway_width, "right")
            way_l = VECT.shift_way(way, runway_width, "left")
            for pol in VECT.ensure_MultiPolygon(VECT.cut_to_tile(runway_pol)).geoms:
                boundary = pol.exterior
                abscissae = [
                    boundary.project(geometry.Point(x)) for x in boundary.coords
                ]
                traverses = []
                for k in range(1, len(way)):
                    try:
                        lin = geometry.LineString(
                            [way_r[k], way_l[k]]
                        ).intersection(runway_pol)
                        if lin.geom_type == "LineString":
                            abs1 = boundary.project(
                                geometry.Point(lin.coords[0])
                            )
                            abs2 = boundary.project(
                                geometry.Point(lin.coords[-1])
                            )
                            traverses.append((abs1, abs2))
                            abscissae += [abs1, abs2]
                    except Exception:
                        # Geometry error on one cross-section of the runway
                        # only; the others still define its outline.
                        pass
                abscissae = sorted(set(abscissae))
                # Not `way`: that is the centerline, still needed for the
                # next piece of a runway cut by the tile edge.
                outline = numpy.round(
                    numpy.array(
                        [
                            boundary.interpolate(x).coords[0]
                            for x in abscissae + [0]
                        ]
                    ),
                    7,
                )
                alti_way = numpy.array(
                    [
                        VECT.weighted_alt(node, alt_idx, alt_dico, tile.dem,
                                          only=runway_ids, shared=shared)
                        for node in outline
                    ]
                ).reshape((len(outline), 1))
                vector_map.insert_way(
                    numpy.hstack([outline, alti_way]), "RUNWAY", check=True
                )
                for (abs1, abs2) in traverses:
                    trav = numpy.round(
                        numpy.array(
                            [
                                boundary.interpolate(abs1).coords[0],
                                boundary.interpolate(abs2).coords[0],
                            ]
                        ),
                        7,
                    )
                    alti_trav = numpy.array(
                        [
                            VECT.weighted_alt(node, alt_idx, alt_dico, tile.dem,
                                              only=runway_ids,
                                              shared=shared)
                            for node in trav
                        ]
                    ).reshape((len(trav), 1))
                    vector_map.insert_way(
                        numpy.hstack([trav, alti_trav]), "DUMMY", check=True
                    )
                pols.append(pol)
        for pol in pols:
            for subpol in VECT.ensure_MultiPolygon(
                pol.difference(
                    ops.unary_union([pol2 for pol2 in pols if pol2 != pol])
                )
            ).geoms:
                seeds["RUNWAY"].append(
                    VECT.seed_point(subpol)
                )
            for subpol in VECT.ensure_MultiPolygon(
                pol.intersection(
                    ops.unary_union([pol2 for pol2 in pols if pol2 != pol])
                )
            ).geoms:
                seeds["RUNWAY"].append(
                    VECT.seed_point(subpol)
                )
        ## Then taxiways
        ## Not sure if it is best to separate them from the runway or not...
        cleaned_taxiway_area = VECT.improved_buffer(
            apt["taxiway"][0].difference(
                VECT.improved_buffer(apt["runway"][0], 5, 0, 0).union(
                    VECT.improved_buffer(apt["hangar"], 20, 0, 0)
                )
            ),
            3,
            2,
            0.5,
        )
        # update it
        apt["taxiway"] = (cleaned_taxiway_area, apt["taxiway"][1])
        # cleaned_taxiway_area=VECT.improved_buffer(
        # apt['taxiway'][0].difference(VECT.improved_buffer(
        # apt['hangar'],20,0,0)),0,1,0.5)
        for pol in VECT.ensure_MultiPolygon(
            VECT.cut_to_tile(cleaned_taxiway_area)
        ).geoms:
            if not pol.is_valid or pol.is_empty or pol.area < 1e-9:
                continue
            way = numpy.round(VECT.refine_way(numpy.array(pol.exterior.coords), 20), 7)
            alti_way = numpy.array(
                [
                    VECT.weighted_alt(node, alt_idx, alt_dico, tile.dem)
                    for node in way
                ]
            ).reshape((len(way), 1))
            vector_map.insert_way(
                numpy.hstack([way, alti_way]), "TAXIWAY", check=True
            )
            for subpol in pol.interiors:
                way = numpy.round(VECT.refine_way(numpy.array(subpol.coords), 20), 7)
                alti_way = numpy.array(
                    [
                        VECT.weighted_alt(node, alt_idx, alt_dico, tile.dem)
                        for node in way
                    ]
                ).reshape((len(way), 1))
                vector_map.insert_way(
                    numpy.hstack([way, alti_way]), "TAXIWAY", check=True
                )
            seeds["TAXIWAY"].append(VECT.seed_point(pol))
        ## Try to bring some aprons with, we are looking for the small ones 
        # along runways, you just need to add the 'include' tag to that apron 
        # in JOSM (local copy)
        for wayid in apt["apron"][1]:
            if (
                wayid not in airport_layer.dicosmtags["w"]
                or "include" not in airport_layer.dicosmtags["w"][wayid]
            ):
                continue
            try:
                way = numpy.round(
                    numpy.array(
                        [
                            airport_layer.dicosmn[nodeid]
                            for nodeid in airport_layer.dicosmw[wayid]
                        ]
                    )
                    - numpy.array([tile.lon, tile.lat]),
                    7,
                )
                way = numpy.round(VECT.refine_way(way, 15), 7)
                apron_pol = geometry.Polygon(way)
                if not apron_pol.is_empty and apron_pol.is_valid:
                    alti_way = numpy.array(
                        [
                            VECT.weighted_alt(node, alt_idx, alt_dico, tile.dem)
                            for node in way
                        ]
                    ).reshape((len(way), 1))
                    vector_map.insert_way(
                        numpy.hstack([way, alti_way]), "APRON", check=True
                    )
                    seeds["APRON"].append(
                        VECT.seed_point(apron_pol)
                    )
            except Exception as e:
                # Geometry from OSM data; this apron is left out of the mesh.
                UI.vprint(
                    2, "     Skipping apron way", wayid,
                    f"({type(e).__name__}: {e}).",
                )
    for surface in ("RUNWAY", "TAXIWAY", "APRON"):
        if seeds[surface]:
            if surface in vector_map.seeds:
                vector_map.seeds[surface] += seeds[surface]
            else:
                vector_map.seeds[surface] = seeds[surface]
    plural_rwy = "s" if total_rwy > 1 else ""
    plural_taxi = "s" if total_taxi > 1 else ""
    UI.vprint(
        1,
        "   Auto-patched",
        total_rwy,
        "runway" + plural_rwy + " and",
        total_taxi,
        "piece" + plural_taxi + " of taxiway.",
    )
    if ramped:
        # Step 2 meshes from the .alt file written before the runways were
        # fitted (smooth_raster_over_airports): write it again, ramped.
        alt_file = FNAMES.alt_file(tile)
        tmp = FNAMES.temp_path_for(alt_file)
        tile.dem.write_to_file(tmp)
        FNAMES.finish_temp_file(tmp, alt_file)
        UI.vprint(1, f"   Elevation data ramped to the runway profiles at "
                  f"{ramped} samples.")
    return ops.unary_union(
        [dico_airports[airport]["runway"][0] for airport in dico_airports]
        + [dico_airports[airport]["taxiway"][0] for airport in dico_airports]
        + [dico_airports[airport]["apron"][0] for airport in dico_airports]
    )

################################################################################
def encode_hangars(tile, dico_airports, vector_map, patches_list):
    seeds = []
    for airport in dico_airports:
        if airport in patches_list:
            continue
        for pol in VECT.ensure_MultiPolygon(
            VECT.cut_to_tile(dico_airports[airport]["hangar"])
        ).geoms:
            way = numpy.array(pol.exterior.coords)
            alt = tile.dem.alt_vec(way)
            if alt.max() - alt.min() <= 1.5:
                alti_way = numpy.ones((len(way), 1)) * numpy.mean(
                    tile.dem.alt_vec(way)
                )
                vector_map.insert_way(
                    numpy.hstack([way, alti_way]), "HANGAR", check=True
                )
                seeds.append(VECT.seed_point(pol))
    if seeds:
        if "HANGAR" in vector_map.seeds:
            vector_map.seeds["HANGAR"] += seeds
        else:
            vector_map.seeds["HANGAR"] = seeds
    return 1

################################################################################
def flatten_helipads(airport_layer, vector_map, tile, treated_area):
    multipol = []
    seeds = []
    total = 0
    # helipads whose boundary is encoded in OSM
    for wayid in (
        x
        for x in airport_layer.dicosmw
        if x in airport_layer.dicosmtags["w"]
        and "aeroway" in airport_layer.dicosmtags["w"][x]
        and airport_layer.dicosmtags["w"][x]["aeroway"] == "helipad"
    ):
        if airport_layer.dicosmw[wayid][0] != airport_layer.dicosmw[wayid][-1]:
            continue
        way = numpy.round(
            numpy.array(
                [
                    airport_layer.dicosmn[nodeid]
                    for nodeid in airport_layer.dicosmw[wayid]
                ]
            )
            - numpy.array([[tile.lon, tile.lat]]),
            7,
        )
        pol = geometry.Polygon(way)
        if (
            (pol.is_empty)
            or (not pol.is_valid)
            or (not pol.area)
            or (pol.intersects(treated_area))
        ):
            continue
        multipol.append(pol)
        # alti_way=numpy.ones((len(way),1))*numpy.mean(tile.dem.alt_vec(way))
        # vector_map.insert_way(numpy.hstack([way,alti_way]),'INTERP_ALT',
        # check=True)
        # seeds.append(VECT.seed_point(pol))
        total += 1
    helipad_area = ops.unary_union(multipol)
    # helipads that are only encoded as nodes, they will be grown into hexagons
    for nodeid in (
        x
        for x in airport_layer.dicosmn
        if x in airport_layer.dicosmtags["n"]
        and "aeroway" in airport_layer.dicosmtags["n"][x]
        and airport_layer.dicosmtags["n"][x]["aeroway"] == "helipad"
    ):
        center = numpy.round(
            numpy.array(airport_layer.dicosmn[nodeid])
            - numpy.array([tile.lon, tile.lat]),
            7,
        )
        if geometry.Point(center).intersects(helipad_area) or geometry.Point(
            center
        ).intersects(treated_area):
            continue
        way = numpy.round(
            center
            + numpy.array(
                [
                    [
                        cos(k * pi / 3) * 9 * GEO.m_to_lon(tile.lat),
                        sin(k * pi / 3) * 9 * GEO.m_to_lat,
                    ]
                    for k in range(7)
                ]
            ),
            7,
        )
        pol = geometry.Polygon(way)
        multipol.append(pol)
        # alti_way=numpy.ones((len(way),1))*numpy.mean(tile.dem.alt_vec(way))
        # vector_map.insert_way(numpy.hstack([way,alti_way]),'INTERP_ALT',
        # check=True)
        # seeds.append(center)
        total += 1
    helipad_area = VECT.ensure_MultiPolygon(
        VECT.cut_to_tile(ops.unary_union(multipol))
    )
    for pol in helipad_area.geoms:
        if (pol.is_empty) or (not pol.is_valid) or (not pol.area):
            continue
        way = numpy.array(pol.exterior.coords)
        alti_way = numpy.ones((len(way), 1)) * numpy.mean(tile.dem.alt_vec(way))
        vector_map.insert_way(
            numpy.hstack([way, alti_way]), "INTERP_ALT", check=True
        )
        seeds.append(VECT.seed_point(pol))
    if seeds:
        if "INTERP_ALT" in vector_map.seeds:
            vector_map.seeds["INTERP_ALT"] += seeds
        else:
            vector_map.seeds["INTERP_ALT"] = seeds
    if total:
        UI.vprint(1, "   Flattened", total, "helipads.")
