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

The fade is measured on step 2.5's masks around the texture, not on the
texture's own mask alone (#174): a texture ends where its tile of the
grid ends, so a shore just beyond its edge was not seen. Two textures
then had different colours along their common edge, and a texture with
no mask of its own (plain water) met its neighbour's photo shallows in a
straight line. Such a texture now gets an all-water mask too, so the
fade goes on across it.
"""
import math
import os
import threading
from collections import OrderedDict

import numpy
import skfmm
from PIL import Image

import O4_Colour_Field as CF
import O4_File_Names as FNAMES
import O4_Geo_Utils as GEO
import O4_Overlay_Utils as OVL
import O4_Sea_Depth as DEPTH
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

# Samples a side of a step 2.5 mask (4096 px) for the fade; 8 px each,
# as fade_weights' sampling of a texture's mask (~10 m at ZL16, 58 N).
BLOCK = 512
# A texture with no mask of its own gets one where the fade is below this
# somewhere in it: the photo's colour still shows there.
FADE_SEEN = 0.98
# Decimated masks kept: a texture's fade reads its mask and its 8
# neighbours, and textures come roughly in grid order.
_BLOCK_CACHE_SIZE = 32

_lock = threading.Lock()
_blocks = OrderedDict()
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


def _block(path):
    """The step 2.5 mask at path as BLOCK x BLOCK uint8 (box averaged),
    cached by path, mtime and size; None if there is none."""
    try:
        st = os.stat(path)
    except OSError:
        return None
    key = (path, st.st_mtime_ns, st.st_size)
    with _lock:
        if key in _blocks:
            _blocks.move_to_end(key)
            return _blocks[key]
    try:
        with Image.open(path) as im:
            arr = numpy.asarray(im.convert("L").resize(
                (BLOCK, BLOCK), Image.Resampling.BOX), dtype=numpy.uint8)
    except OSError:
        return None
    with _lock:
        _blocks[key] = arr
        while len(_blocks) > _BLOCK_CACHE_SIZE:
            _blocks.popitem(last=False)
    return arr


def sea_of_mask(tile, til_x, til_y, zoomlevel, size):
    """(size, size) float32, 1 on the sea of the texture whose top left tile
    is (til_x, til_y), from the step 2.5 mask it lies in; None if it has none
    (all sea or all land there, or the texture is below mask_zl).

    The masks are drawn from the meshes of the tile and its neighbours: on a
    texture over a tile's border they show the sea on both sides, the same
    in both tiles' masks (#286). 255 is land or inland water, the sea is
    below it (its shore blur included)."""
    mask_zl = getattr(tile, "mask_zl", None)
    if mask_zl is None or zoomlevel < mask_zl:
        return None
    factor = 2 ** (zoomlevel - mask_zl)
    m_til_x = (int(til_x / factor) // 16) * 16
    m_til_y = (int(til_y / factor) // 16) * 16
    path = os.path.join(FNAMES.mask_dir(tile.lat, tile.lon),
                        FNAMES.legacy_mask(m_til_x, m_til_y))
    if not os.path.isfile(path):
        return None
    with Image.open(path) as im:
        side = im.size[0] // factor
        x0 = int((til_x - factor * m_til_x) / 16) * side
        y0 = int((til_y - factor * m_til_y) / 16) * side
        part = im.convert("L").crop((x0, y0, x0 + side, y0 + side))
    sea = part.point([255] * 255 + [0])
    return numpy.asarray(sea.resize((size, size), Image.Resampling.BOX),
                         dtype=numpy.float32) / 255


def _mosaic(tile, m_til_x, m_til_y):
    """The masks of block (m_til_x, m_til_y) at mask_zl and of its 8
    neighbours as one (3 BLOCK)^2 array; None if none of them exists.

    Step 2.5 writes a mask only where a shore is near: a block without
    one is all water or all land. The centre is then water (a texture
    with land and no shore near gets no sea triangles to ask for it); a
    neighbour is what the centre's facing edge or corner is, so a coast
    along a block's edge goes on into the next block."""
    folder = FNAMES.mask_dir(tile.lat, tile.lon)
    blocks = {}
    for j in (-1, 0, 1):
        for i in (-1, 0, 1):
            name = FNAMES.legacy_mask(m_til_x + 16 * i, m_til_y + 16 * j)
            block = _block(os.path.join(folder, name))
            if block is None:  # past the tile's border (#286)
                block = _block(os.path.join(folder, FNAMES.MASKS_BEYOND,
                                            name))
            blocks[(i, j)] = block
    if all(b is None for b in blocks.values()):
        return None
    centre = blocks[(0, 0)]
    if centre is None:
        centre = numpy.zeros((BLOCK, BLOCK), numpy.uint8)
    out = numpy.empty((3 * BLOCK, 3 * BLOCK), numpy.uint8)
    for ((i, j), b) in blocks.items():
        if (i, j) == (0, 0):
            b = centre
        elif b is None:
            # the centre's edge or corner facing this block
            rows = {-1: slice(0, 1), 0: slice(None), 1: slice(-1, None)}[j]
            cols = {-1: slice(0, 1), 0: slice(None), 1: slice(-1, None)}[i]
            land = centre[rows, cols].mean() >= SHORE_MASK
            b = numpy.full((BLOCK, BLOCK), 255 if land else 0, numpy.uint8)
        out[(j + 1) * BLOCK:(j + 2) * BLOCK,
            (i + 1) * BLOCK:(i + 2) * BLOCK] = b
    return out


def shore_fade(tile, til_x, til_y, zoomlevel, n=GRID):
    """n x n fade weights (as fade_weights) of the texture whose top left
    tile is (til_x, til_y), measured on step 2.5's masks around it, so a
    shore beyond its edge counts (#174). None if the texture is below
    mask_zl or there are no masks there (the caller then uses the
    texture's own mask)."""
    mask_zl = getattr(tile, "mask_zl", None)
    if mask_zl is None or zoomlevel < mask_zl:
        return None
    factor = 2 ** (zoomlevel - mask_zl)
    m_til_x = (int(til_x / factor) // 16) * 16
    m_til_y = (int(til_y / factor) // 16) * 16
    mosaic = _mosaic(tile, m_til_x, m_til_y)
    if mosaic is None:
        return None
    side = max(1, BLOCK // factor)
    x0 = BLOCK + int((til_x - factor * m_til_x) / 16) * side
    y0 = BLOCK + int((til_y - factor * m_til_y) / 16) * side
    lat_c = GEO.gtile_to_wgs84(til_x + 8, til_y + 8, zoomlevel)[0]
    dx = GEO.webmercator_pixel_size(lat_c, mask_zl) * 4096 / BLOCK
    margin = min(BLOCK, int(math.ceil(FADE_M / dx)) + 2)
    sub = mosaic[y0 - margin:y0 + side + margin,
                 x0 - margin:x0 + side + margin]
    shore = sub >= SHORE_MASK
    if shore.all():
        w = numpy.zeros(sub.shape, numpy.float32)
    elif not shore.any():
        w = numpy.ones(sub.shape, numpy.float32)
    else:
        dist = skfmm.distance(numpy.where(shore, -1.0, 1.0), dx=dx)
        t = numpy.clip(numpy.asarray(dist, dtype=numpy.float32) / FADE_M,
                       0, 1)
        w = t * t * (3 - 2 * t)
    w = numpy.ascontiguousarray(w[margin:margin + side, margin:margin + side])
    return numpy.asarray(Image.fromarray(w).resize(
        (n, n), Image.Resampling.BILINEAR), dtype=numpy.float32)


def big_lake(tile_lat, tile_lon, til_x, til_y, zoomlevel):
    """True if the texture's water drawn like the sea is a lake above (or
    below) the sea by the step 3 mesh (#301). ETOPO holds the height of its
    surface there, 3,810 m on Titicaca: no depth, though it reads as very
    shallow, and the lake kept its photos in blotches."""
    known = CF.big_lakes.get(FNAMES.short_latlon(tile_lat, tile_lon))
    if known is None:
        return False
    (tris, high) = known
    (px, py) = CF._raster_px(tris, til_x, til_y, zoomlevel, 1)
    here = ((px.max(1) > 0) & (px.min(1) < 16)
            & (py.max(1) > 0) & (py.min(1) < 16))
    # by area: the shore's nodes under a sea cliff can lie high too
    area = numpy.abs((px[:, 1] - px[:, 0]) * (py[:, 2] - py[:, 0])
                     - (px[:, 2] - px[:, 0]) * (py[:, 1] - py[:, 0])) * here
    return bool(area[high].sum() > 0.5 * area.sum())


def _water3(tile, til_x, til_y, zoomlevel, n=768):
    """(n, n) float32, 1 on the water drawn like the sea in the 3 x 3
    textures around (til_x, til_y), from step 2.5's masks; all water where
    it has none."""
    mask_zl = getattr(tile, "mask_zl", None)
    if mask_zl is None or zoomlevel < mask_zl:
        return numpy.ones((n, n), numpy.float32)
    factor = 2 ** (zoomlevel - mask_zl)
    m_til_x = (int(til_x / factor) // 16) * 16
    m_til_y = (int(til_y / factor) // 16) * 16
    mosaic = _mosaic(tile, m_til_x, m_til_y)
    if mosaic is None:
        return numpy.ones((n, n), numpy.float32)
    side = max(1, BLOCK // factor)
    x0 = BLOCK + int((til_x - factor * m_til_x) / 16) * side
    y0 = BLOCK + int((til_y - factor * m_til_y) / 16) * side
    sub = mosaic[y0 - side:y0 + 2 * side, x0 - side:x0 + 2 * side]
    return numpy.asarray(Image.fromarray(
        (sub < SHORE_MASK).astype(numpy.float32)).resize(
        (n, n), Image.Resampling.BILINEAR), numpy.float32)


def lake_colours(water3, ref3, tile_lat, tile_lon, til_x, til_y, zoomlevel,
                 xp):
    """The colour (n, n, 3) of a big lake's water: the cloudless reference's,
    as lake_fade's for the smaller ones (#301); xp where it has none. Past
    the tile's border, where no neighbour has a mesh, the masks call land
    water: only what is as dark as the lake counts there."""
    n = numpy.asarray(xp).shape[0]
    k = water3.shape[0]
    (i0, i1, j0, j1) = CF.tile_box(k, tile_lat, tile_lon, til_x - 16,
                                   til_y - 16, zoomlevel, 48)
    light = CF.to_lab(numpy.asarray(ref3.convert("RGB").resize((k, k))))[..., 0]
    own = numpy.zeros(water3.shape, bool)
    own[j0:max(j0, j1), i0:max(i0, i1)] = True
    lake = own & (water3 > 0.5)
    if lake.any():
        water3 = numpy.where(own | (light < numpy.median(light[lake])
                                    + LAKE_LIGHTER), water3, 0
                             ).astype(numpy.float32)
    m_px = _metres_per_cell(til_x, til_y, zoomlevel, 4096)
    (colour, known) = CF.water_colour(ref3, water3, m_px)
    grow = lambda a: numpy.asarray(Image.fromarray(numpy.ascontiguousarray(
        a.astype(numpy.float32))).resize((n, n), Image.Resampling.BILINEAR))
    colour = numpy.stack([grow(colour[..., k]) for k in range(3)], axis=-1)
    known = grow(known)[..., None]
    return known * colour + (1 - known) * numpy.asarray(xp)


def with_depth(w, tile_lat, tile_lon, til_x, til_y, zoomlevel, n,
               image=None, xp=None):
    return with_depth_colours(w, tile_lat, tile_lon, til_x, til_y,
                              zoomlevel, n, image, xp)[0]


def with_depth_colours(w, tile_lat, tile_lon, til_x, til_y, zoomlevel, n,
                       image=None, xp=None, ref3=None, water3=None):
    """w (n x n fade weights, or None) where the sea is shallow enough to
    show its bottom also keeps the photo's colour (#187): the smaller of
    the two weights; None if both are None. Shallow by ETOPO or by the
    photo (image, with X-Plane's colours xp on the n x n grid), where the
    photo's colour is a clear water's (O4_Sea_Depth). Returns (weights,
    the colours to fade toward: xp, but the clear photo's around on
    shallows whose own photo is not clear, DEPTH.shallow_colours). With
    ref3 (the colour reference around the texture) it decides within
    PHOTO_LAT, and the colours to fade toward are its own on shallows (#293);
    beyond it the photo keeps its colour only where it has the reference's:
    clear water's test takes brown for clear too, and brown and black pieces
    of photos stayed as dark straight lines in Cook Inlet (#299), and only
    where the reference shows a clear shallow too (#302). water3: the
    water around the texture if it is a big lake's: ETOPO has no depth there
    and the reference's own colour is the lake's (#301)."""
    if not DEPTH.sea_depth_fade:
        return (w, xp)
    (lat, lon) = _grid_latlon(til_x, til_y, zoomlevel, n)
    if water3 is not None and ref3 is not None and xp is not None:
        return (numpy.ones((n, n), numpy.float32) if w is None else w,
                lake_colours(water3, ref3, tile_lat, tile_lon, til_x, til_y,
                             zoomlevel, xp))
    d = (None if water3 is not None
         else DEPTH.depth_weights(tile_lat, tile_lon, lat, lon))
    if image is None or xp is None:
        s = d
    else:
        small = numpy.asarray(image.convert("RGB").resize(
            (n, n), Image.Resampling.BOX), dtype=numpy.float32)
        m_cell = _metres_per_cell(til_x, til_y, zoomlevel, n)
        if ref3 is not None:
            trusted = DEPTH.photo_trusted_at(
                GEO.gtile_to_wgs84(til_x + 8, til_y + 8, zoomlevel)[0])
            (keep, ref) = DEPTH.reference_weights(ref3, numpy.asarray(xp), d,
                                                  m_cell, not trusted)
        if ref3 is not None and trusted:
            s = 1 - numpy.maximum(
                keep * DEPTH.photo_agrees(small, ref, m_cell)
                * DEPTH.structure(ref3, n, m_cell),
                DEPTH.white_sand(small, ref, m_cell))
            xp = keep[..., None] * ref + (1 - keep[..., None]) * xp
            return (s if w is None else numpy.minimum(w, s), xp)
        (lighter, clear) = DEPTH.photo_weights(small, xp, m_cell)
        if not DEPTH.photo_trusted_at(float(numpy.mean(lat))):
            # ETOPO alone says shallow there; the clear-water test stays
            lighter = numpy.zeros_like(lighter)
            clear = clear * DEPTH.not_mud(small, m_cell)
            if ref3 is not None:
                clear = clear * keep * DEPTH.photo_agrees(small, ref, m_cell)
        s = DEPTH.shallow_weights(d, lighter, clear)
        xp = DEPTH.shallow_colours(small, xp, d, lighter, clear, m_cell)
    if s is None:
        return (w, xp)
    return (s if w is None else numpy.minimum(w, s), xp)


def _metres_per_cell(til_x, til_y, zoomlevel, n):
    lat_c = GEO.gtile_to_wgs84(til_x + 8, til_y + 8, zoomlevel)[0]
    return GEO.webmercator_pixel_size(lat_c, zoomlevel) * 16 * 256 / n


LAKE_LIGHTER = 18.0  # lightness (Lab) over the lake's own: land, #301
PREVIEW_MAX_DEPTH = 500.0  # the preview is asked only where ETOPO has a
# depth under this below the texture (open ocean is deeper)
PREVIEW_SHARE = 0.01  # shallow cells a preview needs for a mask


class PreviewError(OSError):
    """A sea preview's request failed (#250): imagery that did not come,
    so a batch retries the tile later like a texture that failed, not a
    broken DSF that stops the chunk (review 2026-12-23 part 1, R3)."""


def reference_decides(til_x, til_y, zoomlevel):
    """True if the colour reference, not the texture's own photo, says
    where the sea is shallow there (#293)."""
    import O4_Imagery_Utils as IMG
    lat = GEO.gtile_to_wgs84(til_x + 8, til_y + 8, zoomlevel)[0]
    return bool(DEPTH.sea_depth_fade and IMG.colour_field
                and DEPTH.photo_trusted_at(lat))


def _seen_beyond(s, w, n):
    """True if the weights s keep the photo's colour in PREVIEW_SHARE of the
    n x n cells the shore fade w (or None) leaves out."""
    if w is not None:
        w = numpy.asarray(Image.fromarray(numpy.round(w * 255).astype(
            numpy.uint8)).resize((n, n)), numpy.float32) / 255
        s = numpy.where(w < FADE_SEEN, 1.0, s)  # the shore fade's own
    return bool((s < 0.5).mean() >= PREVIEW_SHARE)


def _reference_shallow(tile, til_x, til_y, zoomlevel, w):
    """_preview_shallow by the colour reference (#293)."""
    import O4_Imagery_Utils as IMG
    n = 256
    try:
        ref3 = IMG.colour_reference3(tile, til_x, til_y, zoomlevel,
                                     "sea_depth_fade")
    except IMG.ReferenceMissing as e:
        raise PreviewError(str(e)) from e
    (lat, lon) = _grid_latlon(til_x, til_y, zoomlevel, n)
    xp = map_colours(water_map(tile.lat, tile.lon), tile.lat, tile.lon,
                     lat, lon)
    (keep, _) = DEPTH.reference_weights(
        ref3, numpy.asarray(xp), DEPTH.depth_weights(tile.lat, tile.lon, lat,
                                                     lon),
        _metres_per_cell(til_x, til_y, zoomlevel, n))
    return _seen_beyond(1 - keep, w, n)


def _preview_shallow(tile, til_x, til_y, zoomlevel, provider_code, w):
    """True if the provider's preview of the texture (one piece, 4 levels
    lower) shows clear shallow water that w (the shore fade, or None)
    does not already keep; False if not or not known."""
    import O4_Imagery_Utils as IMG
    provider = IMG.providers_dict.get(provider_code)
    if (provider is None or provider.get("grid_type") != "webmercator"
            or zoomlevel < 4 or til_x % 16 or til_y % 16):
        return False
    report = IMG.ImageryReport()
    with IMG.requests.Session() as session:
        (ok, piece) = IMG.get_wmts_image(zoomlevel - 4, til_x // 16,
                                         til_y // 16, provider, session,
                                         report=report, fallback=False,
                                         max_down_sample=0)
    if not ok:
        if report.failed:
            # not "no image there": a failed request made the texture's
            # sea plain water beside neighbours keeping the photo (review
            # 2026-12-23 step 3, S5); the DSF build fails instead (#250)
            raise PreviewError(f"the {provider_code} preview of texture"
                               f" {til_y}_{til_x} could not be downloaded")
        return False
    n = 256
    rgb = numpy.asarray(piece.convert("RGB").resize((n, n)), numpy.float32)
    wmap = water_map(tile.lat, tile.lon)
    (lat, lon) = _grid_latlon(til_x, til_y, zoomlevel, n)
    xp = map_colours(wmap, tile.lat, tile.lon, lat, lon)
    (lighter, clear) = DEPTH.photo_weights(
        rgb, xp, _metres_per_cell(til_x, til_y, zoomlevel, n))
    return _seen_beyond(DEPTH.shallow_weights(None, lighter, clear), w, n)


def land_texture(tile_lat, tile_lon, til_x, til_y, zoomlevel, size=128):
    """True if most of the texture, within the tile, is land by the step 3
    mesh. Without a mask it is no sea then: six sea triangles centimetres
    wide at its edge made a texture of the Azores' hills an all-water one,
    with X-Plane's blue where the reference has clouds (#307)."""
    tris = CF.all_water.get(FNAMES.short_latlon(tile_lat, tile_lon))
    if tris is None:
        return False
    (i0, i1, j0, j1) = CF.tile_box(size, tile_lat, tile_lon, til_x, til_y,
                                   zoomlevel, 16)
    if i1 <= i0 or j1 <= j0:
        return False
    water = CF.water_raster(tris, til_x, til_y, zoomlevel, size)
    return water is None or float(water[j0:j1, i0:i1].mean()) < 0.5


def fade_only_mask(tile, til_x, til_y, zoomlevel, *args):
    """For a texture with sea triangles and no mask of its own: an
    all-water mask (L, as MASK.needs_mask's) if the photo's water near a
    shore beyond its edge still shows in its neighbours, so its sea
    triangles take the photo's colour faded as theirs, not plain water
    meeting it in a straight line (#174); else None. Only with XP12
    water in the DDS and X-Plane's water maps found."""
    if (getattr(tile, "water_tech", None) != "XP12"
            or not getattr(tile, "imprint_masks_to_dds", False)):
        return None
    if water_map(tile.lat, tile.lon) is None:
        return None
    if land_texture(tile.lat, tile.lon, til_x, til_y, zoomlevel):
        return None
    if DEPTH.sea_depth_fade and big_lake(tile.lat, tile.lon, til_x, til_y,
                                         zoomlevel):
        # the whole lake in the reference's colour, no plain water in it
        size = max(1, 4096 // 2 ** (zoomlevel - tile.mask_zl))
        return Image.new("L", (size, size), 0)
    w = shore_fade(tile, til_x, til_y, zoomlevel, GRID)
    (lat, lon) = _grid_latlon(til_x, til_y, zoomlevel, GRID)
    d = DEPTH.depth_weights(tile.lat, tile.lon, lat, lon)
    # the photo's colour kept on a shallow bank, however far from a shore
    # (#187): by ETOPO, or where ETOPO's depth is not open ocean's by the
    # provider's preview (ETOPO's banks can be an interpolated slope)
    shallow = d is not None and (d < FADE_SEEN).any() and (
        w is None or (numpy.minimum(w, d) < FADE_SEEN).any())
    if (not shallow and DEPTH.sea_depth_fade
            and DEPTH.photo_trusted_at(float(numpy.mean(lat)))):
        depth = DEPTH.depths(tile.lat, tile.lon, lat[::8], lon[::8])
        if depth is None or float(depth.min()) < PREVIEW_MAX_DEPTH:
            if reference_decides(til_x, til_y, zoomlevel):
                shallow = _reference_shallow(tile, til_x, til_y, zoomlevel, w)
            else:
                shallow = _preview_shallow(tile, til_x, til_y, zoomlevel,
                                           args[0] if args else None, w)
    if not shallow and (w is None or not ((w > 0) & (w < FADE_SEEN)).any()):
        return None
    size = max(1, 4096 // 2 ** (zoomlevel - tile.mask_zl))
    return Image.new("L", (size, size), 0)


def blend_water_colour(image, mask, tile_lat, tile_lon, til_x, til_y,
                       zoomlevel, srcs=None, fade=None, ref3=None,
                       water3=None):
    """image (RGB, square) with its colour under the water faded into
    X-Plane's own water colour away from the shore (#173). mask: the
    texture's alpha mask (L, any size, 255 land, 0 water). fade: the
    weights from shore_fade, if any (#174); else they come from mask.
    ref3: the colour reference around the texture, if any (#293, #299);
    water3: _water3 if its water is a big lake (#301).
    Returns image unchanged if X-Plane's maps are not found."""
    wmap = water_map(tile_lat, tile_lon, srcs)
    if wmap is None:
        return image
    mask_arr = numpy.asarray(mask, dtype=numpy.uint8)
    size = image.size[0]
    lat_c = GEO.gtile_to_wgs84(til_x + 8, til_y + 8, zoomlevel)[0]
    metres_per_px = (GEO.webmercator_pixel_size(lat_c, zoomlevel)
                     * size / mask_arr.shape[0])
    n = min(GRID, size)
    if fade is not None and fade.shape == (n, n):
        w = fade
    else:
        w = fade_weights(mask_arr, metres_per_px, n)
    (lat, lon) = _grid_latlon(til_x, til_y, zoomlevel, n)
    xp = map_colours(wmap, tile_lat, tile_lon, lat, lon)
    (w, xp) = with_depth_colours(w, tile_lat, tile_lon, til_x, til_y,
                                 zoomlevel, n, image, xp, ref3, water3)
    if w is None or not w.any():
        return image
    # Both at full size: the colours and the fade vary over tens of metres
    # at most, a bilinear enlargement of the grid is exact enough.
    xp_im = Image.fromarray(numpy.round(xp).astype(numpy.uint8)).resize(
        image.size, Image.Resampling.BILINEAR)
    w_im = Image.fromarray(
        numpy.round(w * 255).astype(numpy.uint8)).resize(
        image.size, Image.Resampling.BILINEAR)
    return Image.composite(xp_im, image.convert("RGB"), w_im)
