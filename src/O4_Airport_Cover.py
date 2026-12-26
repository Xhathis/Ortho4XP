"""Where step 3 raises the zoom level around airports (#287).

cover_airports_with_highres asks for every place an aircraft can land.
Each tile used to take the airports step 1 had kept for its own mesh:

- only those inside the tile, so a cover that reached over the tile's
  border was cut there and the next tile went on at its own zoom level;
- without helipads, heliports, small fields and strips mapped as a single
  point, which step 1 drops because they need no levelling.

Here the places come from the OSM airport layers of the tile and its eight
neighbours and from X-Plane's apt.dat (strips, water runways and helipads
OSM may not have). Every place gives its own box, from its coordinates
alone, so two neighbours find the same boxes whichever is built first.
"""
import os

import O4_File_Names as FNAMES
import O4_Geo_Utils as GEO
import O4_OSM_Extract as EXTRACT
import O4_OSM_Utils as OSM
import O4_Overlay_Utils as OVL
import O4_UI_Utils as UI
import O4_XP_Airports as XPAPT
from O4_Airport_Utils import is_aerodrome_tags

# Places by themselves, and surfaces that belong to one (an airfield may be
# mapped by its runway alone, and a large one reaches beyond its runways).
PLACES = {"aerodrome", "airstrip", "heliport", "helipad", "seaplane_base"}
SURFACES = {"runway", "stopway", "taxiway", "taxilane", "apron", "hangar"}
# "ICAO": a surface this near (m) to an airport with a code is part of it,
# as attach_surfaces_to_airports has it.
ATTACH_M = 3500


def _bounds(points):
    (lons, lats) = zip(*points)
    return (min(lats), min(lons), max(lats), max(lons))


def _grow(box, metres):
    """box (lat0, lon0, lat1, lon1) with metres added on each side; the
    longitudes at the box's own latitude, not the tile's: both tiles of a
    border must get the same box."""
    (lat0, lon0, lat1, lon1) = box
    dlat = metres * GEO.m_to_lat
    dlon = metres * GEO.m_to_lon(min(max(abs(lat0), abs(lat1)), 89.0))
    return (lat0 - dlat, lon0 - dlon, lat1 + dlat, lon1 + dlon)


def _overlap(a, b):
    return a[0] <= b[2] and b[0] <= a[2] and a[1] <= b[3] and b[1] <= a[3]


def layer_boxes(layer, icao_only=False):
    """[(lat0, lon0, lat1, lon1)] of the landing places in an OSM airport
    layer. icao_only: those with an ICAO code, and the surfaces at them."""
    places = []
    surfaces = []
    for osmtype in ("n", "w", "r"):
        for (osmid, tags) in layer.dicosmtags[osmtype].items():
            is_place = (tags.get("aeroway") in PLACES
                        or is_aerodrome_tags(tags))
            if not is_place and (osmtype == "n"
                                 or tags.get("aeroway") not in SURFACES):
                continue
            try:
                if osmtype == "n":
                    points = [layer.dicosmn[osmid]]
                elif osmtype == "w":
                    points = [layer.dicosmn[n] for n in layer.dicosmw[osmid]]
                else:
                    points = [layer.dicosmn[n]
                              for ring in layer.dicosmr[osmid]["outer"]
                              for n in ring]
            except KeyError:
                continue  # a way or relation the layer has only in part
            if not points:
                continue
            if not is_place:
                surfaces.append(_bounds(points))
            elif not icao_only or "icao" in tags:
                places.append(_bounds(points))
    if icao_only:
        near = [_grow(b, ATTACH_M) for b in places]
        surfaces = [s for s in surfaces if any(_overlap(s, b) for b in near)]
    return places + surfaces


def _tile_layer(lat, lon):
    """The OSM airport layer of a tile from its cache, or from the extract
    answer prepared to replace it when that is newer (in a batch the next
    tile's step 1 may not have run yet); None when there is neither. Only
    reads: the answer stays for that tile's step 1."""
    import O4_Vector_Map as VMAP
    import O4_Geofabrik as GEOFABRIK
    paths = [FNAMES.osm_cached(lat, lon, "airports"),
             EXTRACT.answer_path(lat, lon, "airports")]
    tags = OSM.layer_tags(VMAP.AIRPORT_QUERIES,
                          GEOFABRIK.TAGS_OF_INTEREST["airports"])

    def age(path):
        try:
            return os.path.getmtime(path)
        except OSError:
            return 0

    # Twice: that step 1 may just be replacing the one by the other.
    for path in 2 * sorted(paths, key=age, reverse=True):
        if not os.path.isfile(path):
            continue
        layer = OSM.OSM_layer()
        try:
            if layer.update_dicosm(path, *tags):
                return layer
        except (OSError, EOFError, ValueError, IndexError):
            pass
    return None


def cover_boxes(tile):
    """The landing places (absolute lat0, lon0, lat1, lon1) whose cover may
    reach tile, or None when the tile's own OSM airports are not on disk."""
    icao_only = tile.cover_airports_with_highres == "ICAO"
    boxes = []
    unknown = 0
    for dlat in (0, -1, 1):
        for dlon in (0, -1, 1):
            lat = tile.lat + dlat
            if not -90 <= lat < 90:
                continue
            # across the antimeridian: the neighbour's name and longitudes
            lon = (tile.lon + dlon + 180) % 360 - 180
            layer = _tile_layer(lat, lon)
            if layer is None:
                if not (dlat or dlon):
                    return None
                unknown += 1
                continue
            shift = tile.lon + dlon - lon
            boxes += [(a, b + shift, c, d + shift)
                      for (a, b, c, d) in layer_boxes(layer, icao_only)]
    if unknown:
        UI.vprint(1, "   NOTE:", unknown, "neighbouring tile(s) have no OSM",
                  "airport data here: only X-Plane's own airports are known",
                  "there.")
    if not icao_only:
        for (a, b, c, d) in XPAPT.landing_boxes(
                (OVL.custom_overlay_src, OVL.custom_overlay_src_alternate)):
            shift = 360 * round((tile.lon - b) / 360)
            boxes.append((a, b + shift, c, d + shift))
    # What is out of reach: a texture is at most 16 tiles of cover_zl more
    # than the extent; a degree is far more than both.
    reach = (tile.lat - 1, tile.lon - 1, tile.lat + 2, tile.lon + 2)
    return sorted({b for b in boxes if _overlap(b, reach)})


def grown_to_textures(box, extent_km, zoomlevel):
    """box with extent_km added on each side, out to whole textures."""
    (lat0, lon0, lat1, lon1) = _grow(box, 1000 * extent_km)
    (x0, y0) = GEO.wgs84_to_orthogrid(lat1, lon0, zoomlevel)
    (x1, y1) = GEO.wgs84_to_orthogrid(lat0, lon1, zoomlevel)
    (lat1, lon0) = GEO.gtile_to_wgs84(x0, y0, zoomlevel)
    (lat0, lon1) = GEO.gtile_to_wgs84(x1 + 16, y1 + 16, zoomlevel)
    return (lat0, lon0, lat1, lon1)
