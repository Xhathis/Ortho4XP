"""X-Plane 12's own water colour under the masked sea textures (#173).

With XP12 water and imprint_masks_to_dds, a sea triangle whose texture has
a mask gets a terrain with WATER_COLOR_MASK: X-Plane uses the texture's RGB
under the water (alpha 0) as the water colour, wholly (tested 2026-12-09
on +61-046 with magenta, black and white there). A sea triangle in a
texture without a mask is plain X-Plane water, coloured from X-Plane's
own map Resources/bitmaps/world/water/<10x10>/<tile>.png (512 px per
degree, north up; any.png, one colour, where a tile has none). Where the
photo's sea differs from that map (glacial silt at Narsarsuaq, another
season, sun glint), every edge between the two kinds of triangles showed
as a straight-edged patch, kilometres out on open water.

So the photo's colour under the water is faded into the map's colour
within FADE_M of the shore: near the shore the photo's shallows stay, and
farther out both kinds of triangles have the same colour.
"""
import math
import os
import threading

import numpy
import skfmm
from PIL import Image

import O4_Geo_Utils as GEO
import O4_Overlay_Utils as OVL
import O4_UI_Utils as UI

# Width of the fade from the photo's water colour to X-Plane's (m). 300 m
# looked natural in X-Plane on +61-046 (the user, 2026-12-09).
FADE_M = 300.0
# The shore: mask values from here up count as land (the masks go from
# 255 on land to 0 over masks_width). The faint tail below it, and DXT5's
# alpha noise, must not start the fade (a test that did kept the photo's
# colour 700 m out).
SHORE_MASK = 128
# The fade is computed on a grid of at most this many samples a side.
GRID = 512
MAP_PX_PER_DEG = 512
WATER_REL = os.path.join("Resources", "bitmaps", "world", "water")

_lock = threading.Lock()
_maps = {}
_noted = set()


def xplane_root(srcs):
    """X-Plane's folder from the Global Scenery folders the overlay settings
    name (".../Global Scenery/X-Plane 12 Global Scenery"), if it holds the
    water colour maps; else None."""
    for src in srcs:
        if not src:
            continue
        root = os.path.dirname(os.path.dirname(os.path.normpath(src)))
        if os.path.isdir(os.path.join(root, WATER_REL)):
            return root
    return None


def map_path(root, lat, lon):
    """X-Plane's water colour map for tile (lat, lon), or its any.png."""
    folder = "{:+03d}{:+04d}".format(
        int(math.floor(lat / 10)) * 10, int(math.floor(lon / 10)) * 10)
    path = os.path.join(root, WATER_REL, folder,
                        "{:+03d}{:+04d}.png".format(lat, lon))
    if os.path.isfile(path):
        return path
    path = os.path.join(root, WATER_REL, "any.png")
    return path if os.path.isfile(path) else None


def water_map(lat, lon, srcs=None):
    """X-Plane's water colours for tile (lat, lon) as a float32 RGB array,
    north up (any.png: one colour, 1 x 1), cached; None if X-Plane's maps
    are not found (the photo's colour then stays, as before #173)."""
    key = (lat, lon)
    with _lock:
        if key in _maps:
            return _maps[key]
    if srcs is None:
        srcs = (OVL.custom_overlay_src, OVL.custom_overlay_src_alternate)
    root = xplane_root(srcs)
    path = map_path(root, lat, lon) if root else None
    arr = None
    if path:
        try:
            with Image.open(path) as im:
                arr = numpy.asarray(im.convert("RGB"), dtype=numpy.float32)
        except OSError as e:
            UI.lvprint(1, "WARNING: could not read X-Plane's water colours",
                       path, f"({e}).")
        else:
            if os.path.basename(path) == "any.png":
                arr = arr.reshape(-1, 3).mean(axis=0).reshape(1, 1, 3)
    elif "root" not in _noted:
        _noted.add("root")
        UI.lvprint(
            1, "   NOTE: X-Plane's water colour maps were not found next to",
            "custom_overlay_src: masked sea textures keep the photo's",
            "colour offshore, which can show as patches in XP12 water.")
    with _lock:
        _maps[key] = arr
    return arr


def _grid_latlon(til_x, til_y, zoomlevel, n):
    """Latitudes (n rows) and longitudes (n columns) of the centres of an
    n x n grid over the texture whose top left tile is (til_x, til_y)."""
    centres = (numpy.arange(n) + 0.5) * (16 * 256 / n)
    scale = 2 ** (zoomlevel + 7)
    lon = ((til_x * 256 + centres) / scale - 1) * 180
    rat_y = 1 - (til_y * 256 + centres) / scale
    lat = 360 / math.pi * numpy.arctan(numpy.exp(math.pi * rat_y)) - 90
    return (lat, lon)


def map_colours(wmap, tile_lat, tile_lon, lat, lon):
    """X-Plane's water colours (len(lat) x len(lon) x 3, float32) at those
    latitudes and longitudes, bilinear; outside the tile the edge's."""
    if wmap.shape[0] == 1:
        return numpy.broadcast_to(wmap, (len(lat), len(lon), 3))
    (h, w) = wmap.shape[:2]
    c = numpy.clip((lon - tile_lon) * (w / 1.0) - 0.5, 0, w - 1.000001)
    r = numpy.clip((tile_lat + 1 - lat) * (h / 1.0) - 0.5, 0, h - 1.000001)
    (c0, r0) = (c.astype(int), r.astype(int))
    (fc, fr) = ((c - c0)[None, :, None], (r - r0)[:, None, None])
    top = wmap[r0][:, c0] * (1 - fc) + wmap[r0][:, c0 + 1] * fc
    bottom = wmap[r0 + 1][:, c0] * (1 - fc) + wmap[r0 + 1][:, c0 + 1] * fc
    return top * (1 - fr) + bottom * fr


def fade_weights(mask, metres_per_px, n):
    """n x n weights (float32, 0 = photo, 1 = X-Plane's colour) from a mask
    (2D uint8, any size): a smoothstep over FADE_M of the distance from the
    shore (mask >= SHORE_MASK)."""
    step = max(1, max(mask.shape) // GRID)
    shore = mask[::step, ::step] >= SHORE_MASK
    if shore.all():
        return numpy.zeros((n, n), numpy.float32)
    if not shore.any():
        return numpy.ones((n, n), numpy.float32)
    dist = skfmm.distance(numpy.where(shore, -1.0, 1.0),
                          dx=metres_per_px * step)
    t = numpy.clip(numpy.asarray(dist, dtype=numpy.float32) / FADE_M, 0, 1)
    w = t * t * (3 - 2 * t)
    return numpy.asarray(Image.fromarray(w).resize((n, n),
                         Image.Resampling.BILINEAR), dtype=numpy.float32)


def blend_water_colour(image, mask, tile_lat, tile_lon, til_x, til_y,
                       zoomlevel, srcs=None):
    """image (RGB, square) with its colour under the water faded into
    X-Plane's own water colour away from the shore (#173). mask: the
    texture's alpha mask (L, any size, 255 land, 0 water). Returns image
    unchanged if X-Plane's maps are not found."""
    wmap = water_map(tile_lat, tile_lon, srcs)
    if wmap is None:
        return image
    mask_arr = numpy.asarray(mask, dtype=numpy.uint8)
    size = image.size[0]
    lat_c = GEO.gtile_to_wgs84(til_x + 8, til_y + 8, zoomlevel)[0]
    metres_per_px = (GEO.webmercator_pixel_size(lat_c, zoomlevel)
                     * size / mask_arr.shape[0])
    n = min(GRID, size)
    w = fade_weights(mask_arr, metres_per_px, n)
    if not w.any():
        return image
    (lat, lon) = _grid_latlon(til_x, til_y, zoomlevel, n)
    xp = map_colours(wmap, tile_lat, tile_lon, lat, lon)
    # Both at full size: the colours and the fade vary over tens of metres
    # at most, a bilinear enlargement of the grid is exact enough.
    xp_im = Image.fromarray(numpy.round(xp).astype(numpy.uint8)).resize(
        image.size, Image.Resampling.BILINEAR)
    w_im = Image.fromarray(
        numpy.round(w * 255).astype(numpy.uint8)).resize(
        image.size, Image.Resampling.BILINEAR)
    return Image.composite(xp_im, image.convert("RGB"), w_im)
