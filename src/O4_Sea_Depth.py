"""Sea depth for the colour under XP12 water (#187).

With XP12 water the colour of the texture under a sea triangle is the
water's colour; #173 fades the photo's colour into X-Plane's own map
colour over FADE_M (300 m) from the shore, so masked and plain water
triangles meet in one colour. But where the sea is shallow the photo
shows the bottom far beyond 300 m: sand banks, reefs, fjord sills, the
Bahamas' turquoise. There X-Plane's flat colour replaced it.

With sea_depth_fade on, the photo's colour also stays where the sea is
shallower than DEPTH_PHOTO and fades to X-Plane's colour by DEPTH_XP
(smoothstep), whatever the distance to the shore. Depth: NOAA ETOPO 2022
15" (about 460 m; GEBCO in the open ocean, national surveys near the
coasts), read per tile from NOAA's cloud-optimised files and kept as
Elevation_data/<block>/<tile>_ETOPO.tif (a few hundred kB).

A tile whose depth cannot be read gets #173's fade alone, for all its
textures (the failure is remembered for the run and logged once), so the
textures of one tile never mix both.

ETOPO alone is not enough: over the Bahamas' banks, away from surveys, it
is a smooth interpolated slope (+26-078: -8 to -324 m where the photo
shows a bank a few metres deep). So the photo also says where its bottom
shows (photo_weights): its water is lighter than X-Plane's deep colour
(LIGHTER_L, smoothed over LIGHT_SIGMA_M) - the basis of satellite-derived
bathymetry. Either kind of shallow keeps the photo, but only where its
colour is a clear water's (CLEAR_SAT, GREEN_BLUE over COLOUR_SIGMA_M):
saturated turquoise to green, which GO2's grey placeholder pieces, haze
and its blue-violet deep water are not (the lab build of +26-078,
2026-12-13, kept them on ETOPO's shallows).

The photo is trusted only within PHOTO_LAT of the equator: glacial silt
makes cold fjords turquoise (Ranfjord, +66+013; Greenland's fjord heads),
and there the photo test kept GO2's capture seams over deep water, the
patches #173 removed (overnight review, 2026-12-13: 9 northern tiles, up
to 87% of a texture's offshore water kept). Clear tropical and
Mediterranean shallows lie within it; north and south of it only ETOPO
says where the sea is shallow (good surveys in Norway and Iceland), still
where the photo's colour is a clear water's: ETOPO's 460 m cells count a
narrow fjord as land, and without that test the whole fjord kept its
photo.

With colour_field on, the reference decides instead of the photo within
PHOTO_LAT (reference_weights, #293). Every photo was judged on its own
colour, and photos of one bank differ by their capture: at Eleuthera
(+25-077) a green photo among blue ones kept its colour along its edges
and faded inside, a square frame in the sea; in Abaco's lagoon a bank
ended in a straight line at its texture's edge. The reference (cloudless
Sentinel-2) is one image across textures: where it shows clear shallow
water the sea takes its colour, elsewhere X-Plane's, and the photo keeps
its detail there only where it has the reference's colour (photo_agrees):
clouds, haze, grey pieces and captures of another tint give way to it.

Beyond PHOTO_LAT ETOPO still says where it is shallow, and the photo stays
only where it has the reference's colour and is no mud (not_mud, #299), and
where the reference is lighter than X-Plane's deep water too (#302): over the
North Sea it is clouded and grey, and lent the photos dark blotches and the
edge of a satellite's swath.
"""
import math
import os
import threading

import numpy

import O4_File_Names as FNAMES
import O4_UI_Utils as UI

try:
    from osgeo import gdal
    gdal.UseExceptions()
    has_gdal = True
except ImportError:
    has_gdal = False

sea_depth_fade = False
DEPTH_PHOTO = 10.0
DEPTH_XP = 30.0
ETOPO_URL = ("https://www.ngdc.noaa.gov/mgg/global/relief/ETOPO2022/data/"
             "15s/15s_surface_elev_gtif/ETOPO_2022_v1_15s_{}_surface.tif")
LIGHTER_L = (8.0, 20.0)   # photo lighter than X-Plane's water (luma):
# not kept at the first, fully at the second
LIGHT_SIGMA_M = 100.0     # its lightness smoothed over this (a bank, not
# a wave crest)
CLEAR_SAT = (0.2, 0.3)    # a clear water's saturation: none below, all above
GREEN_BLUE = (-15.0, -5.0)  # and green - blue (turquoise to green, not
# blue-violet)
COLOUR_SIGMA_M = 25.0     # its colour smoothed over this (a wider blur
# let a grey placeholder's border pass as turquoise)
# Shallow water whose photo is no clear water's colour (a white capture
# strip in Anegada's reef, 2026-12-18) takes the clear photo's colour
# around it, from this far (Gaussian sigma), not X-Plane's deep colour: a
# navy bar in a turquoise reef. With less clear photo around than
# FILL_SHARE it goes toward X-Plane's colour as before.
FILL_SIGMA_M = 120.0
FILL_SHARE = 0.2
# Only water this light (luma: none below, all above) and grey (saturation:
# all below, none above) is filled: pale blue and grey-green captures of
# deep water around Anegada (luma 60-105) took the reef's colour too, a
# halo around the island; the strip is luma 196, saturation 0.06.
FILL_L = (140.0, 170.0)
FILL_SAT = (0.12, 0.2)
REF_COLOUR_M = 40.0  # the reference's colour smoothed over this: its
# 10-36 m pixels and JPEG blocks
REF_SIGMA_M = 60.0  # and, on top, for the decision where it is shallow
# Water nearly black in the reference (luma: not kept at the first, fully at
# the second) is deep, whatever ETOPO says: the lagoon of Male's atoll (8 m
# by ETOPO, 40-60 m in truth) is 12-23, the seagrass banks south of Nassau
# 25-50. Not compared with X-Plane's colour: that left the banks in patches.
REF_DARK_L = (20.0, 27.0)
# Muddy water lies about that dark: the Gulf of Bangkok's (+13+100) fell on
# either side from one km to the next, X-Plane's blue in ragged patches in
# green (#305). It is greener than blue by 8 to 17 (none below, all above;
# deep water -3 to -15), and no darker than this (luma; 17 to 25 there, 15
# off Dubai, where it made dark spots).
REF_MUD = (2.0, 8.0)
REF_MUD_L = (13.0, 17.0)
# Green water this light is no open sea, however deep ETOPO has it: the
# straits at Singapore (30 to 60 m; luma 32 to 65, green - blue -2 to 15)
# were navy patches in teal (#309). Deep sea has -11 to -14, Bangkok's -3 to -7.
REF_GREEN = (-6.0, 0.0)
REF_GREEN_L = (24.0, 32.0)
# Bright bottoms have no clear water's saturation: mud banks (greener than
# blue by this, Surabaya) and white sand just under water (luma in the
# reference and in the photo: a cloud is in one of them only; Tarawa) were
# navy beside the land (#308). Mud only where ETOPO has it shallow.
MUD_BANK = (0.0, 8.0)
WHITE_SAND_L = (110.0, 150.0)
# Water the reference shows even (standard deviation of its luma over this
# far: mud 1 to 2, reefs 4 to 13) takes its colour alone: a photo has nothing
# to add there but its pieces' straight edges (Singapore, Surabaya, #309).
EVEN_SIGMA_M = 150.0
EVEN_L = (1.5, 3.0)
EVEN_BRIGHT_L = (70.0, 100.0)  # a sand bank this light keeps the photo's
# ripples, however even the reference has it
AGREE_LAB = (6.0, 15.0)  # the photo's distance from the reference (CIE Lab,
AGREE_SIGMA_M = 100.0    # over this): its own detail is kept / is not
LUMA = numpy.array([0.299, 0.587, 0.114], numpy.float32)
PHOTO_LAT = 40.0  # the photo test only for tiles nearer the equator
BROWN_DARK = (80.0, 110.0)  # beyond it brown water (red not below green, over
BROWN_G_R = 6.0  # this much) this dark (luma) is mud or a photo's fault, not
# a clear shallow; tidal flats are lighter
PX_PER_DEG = 240
MARGIN_DEG = 0.25  # textures and their fade reach beyond the tile's edge

_lock = threading.Lock()
_grids = {}
_failed = set()
_told = set()
ETOPO_TRIES = 6
ETOPO_WAIT = 30  # s, times the try's number (7.5 min in all)  # (tile, consequence) logged


def tile_file(lat, lon):
    return FNAMES.base_file_name(lat, lon) + "_ETOPO.tif"


def etopo_name(lat, lon):
    """The 15 x 15 degree ETOPO file holding the point (lat, lon), named
    by its top left corner."""
    top = 15 * math.floor(lat / 15) + 15
    left = 15 * math.floor(lon / 15)
    return "{}{:02d}{}{:03d}".format("N" if top >= 0 else "S", abs(top),
                                     "E" if left >= 0 else "W", abs(left))


def photo_trusted(tile_lat):
    """True if the photo may say where the sea is shallow (PHOTO_LAT), by
    the tile's middle."""
    return abs(tile_lat + 0.5) < PHOTO_LAT


def photo_trusted_at(lat):
    """photo_trusted by a texture's own latitude (its centre, degrees): by
    the tile's middle the rule switched along the tile border nearest
    PHOTO_LAT (40 S between -40 and -41 at Cook Strait), the two tiles
    each converting their half of a border texture by another rule
    (review 2026-12-23 step 3, S9; #269). By the texture, both tiles
    decide alike."""
    return abs(lat) < PHOTO_LAT


def _bounds(lat, lon):
    return (lon - MARGIN_DEG, lat - MARGIN_DEG,
            lon + 1 + MARGIN_DEG, lat + 1 + MARGIN_DEG)


def _sources(bounds):
    names = set()
    for y in (bounds[1], bounds[3] - 1e-9):
        for x in (bounds[0], bounds[2] - 1e-9):
            names.add(etopo_name(y, min(max(x, -180), 180 - 1e-9)))
    return [ETOPO_URL.format(n) for n in sorted(names)]


def make_tile(lat, lon):
    """Write the tile's ETOPO extract; True if done. ETOPO_TRIES tries
    (a dropped connection must not leave the tile with a fade or sea floor
    unlike its neighbours'), then the last error is raised."""
    import time
    for attempt in range(ETOPO_TRIES):
        try:
            return _make_tile_once(lat, lon)
        except (RuntimeError, OSError) as e:
            last = e
            if attempt + 1 < ETOPO_TRIES:
                # GDAL keeps what /vsicurl/ saw (a failed read too)
                gdal.VSICurlClearCache()
                time.sleep(ETOPO_WAIT * (attempt + 1))
    raise last


def _make_tile_once(lat, lon):
    b = _bounds(lat, lon)
    srcs = [u if os.path.isfile(u) else "/vsicurl/" + u for u in _sources(b)]
    gdal.SetConfigOption("GDAL_DISABLE_READDIR_ON_OPEN", "EMPTY_DIR")
    vrt = gdal.BuildVRT("", srcs)
    n = int(round((1 + 2 * MARGIN_DEG) * PX_PER_DEG))
    path = tile_file(lat, lon)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = FNAMES.temp_path_for(path)
    gdal.Warp(tmp, vrt, format="GTiff", outputBounds=b, width=n, height=n,
              resampleAlg="bilinear", dstSRS="EPSG:4326",
              outputType=gdal.GDT_Float32,
              creationOptions=["COMPRESS=DEFLATE", "PREDICTOR=3"])
    vrt = None
    os.replace(tmp, path)
    return True


def _grid(lat, lon, consequence="its textures over the sea are not"
          " converted."):
    """(array, bounds) of the tile's elevations (m, the sea negative), or
    None if they cannot be had (logged once, with consequence: what the
    caller does without them)."""
    key = (lat, lon)
    with _lock:
        if key in _grids:
            return _grids[key]
        if key in _failed:
            # each caller's consequence once (sea_depth_fade's and
            # sea_bathymetry's differ)
            if (key, consequence) not in _told:
                _told.add((key, consequence))
                UI.lvprint(1, "   WARNING: no sea depth for tile",
                           FNAMES.short_latlon(lat, lon), "(see above):",
                           consequence)
            return None
        try:
            if not os.path.isfile(tile_file(lat, lon)):
                if not has_gdal:
                    raise RuntimeError("no Gdal")
                make_tile(lat, lon)
            a = gdal.Open(tile_file(lat, lon)).ReadAsArray().astype(
                numpy.float32)
        except (RuntimeError, OSError, ValueError, AttributeError) as e:
            _failed.add(key)
            _told.add((key, consequence))
            # a cut or corrupt extract is made again by the next run
            try:
                os.remove(tile_file(lat, lon))
            except OSError:
                pass
            UI.lvprint(1, "   WARNING: no sea depth for tile",
                       FNAMES.short_latlon(lat, lon),
                       f"({type(e).__name__}: {e}):", consequence)
            return None
        _grids[key] = (a, _bounds(lat, lon))
        return _grids[key]


def _smooth(t):
    t = numpy.clip(t, 0.0, 1.0)
    return t * t * (3 - 2 * t)


def _blur(rgb, sigma_px):
    """rgb (n, n, 3) float, Gaussian blur of sigma_px (PIL, per band)."""
    from PIL import Image, ImageFilter
    if sigma_px < 0.5:
        return rgb
    bands = []
    for c in range(3):
        im = Image.fromarray(numpy.clip(rgb[..., c], 0, 255).astype(numpy.uint8))
        bands.append(numpy.asarray(
            im.filter(ImageFilter.GaussianBlur(sigma_px)), numpy.float32))
    return numpy.stack(bands, axis=-1)


def photo_weights(rgb, xp, metres_per_px):
    """(lighter, clear), each (n, n) in 0..1, of a photo (rgb, (n, n, 3),
    0-255) over X-Plane's water colours xp on the same grid: how far its
    water is lighter than X-Plane's (its bottom shows), and how far its
    colour is a clear water's."""
    rgb = numpy.asarray(rgb, numpy.float32)
    light = _blur(rgb, LIGHT_SIGMA_M / metres_per_px)
    col = _blur(rgb, COLOUR_SIGMA_M / metres_per_px)
    diff = light @ LUMA - numpy.asarray(xp, numpy.float32) @ LUMA
    lighter = _smooth((diff - LIGHTER_L[0]) / (LIGHTER_L[1] - LIGHTER_L[0]))
    (mx, mn) = (col.max(axis=-1), col.min(axis=-1))
    sat = (mx - mn) / numpy.maximum(mx, 1.0)
    clear = (_smooth((sat - CLEAR_SAT[0]) / (CLEAR_SAT[1] - CLEAR_SAT[0]))
             * _smooth((col[..., 1] - col[..., 2] - GREEN_BLUE[0])
                       / (GREEN_BLUE[1] - GREEN_BLUE[0])))
    return (lighter.astype(numpy.float32), clear.astype(numpy.float32))


def not_mud(rgb, metres_per_px):
    """(n, n) in 0..1: 0 where the photo's water is dark and brown, or
    nearly black. Its saturation and its green over blue pass photo_weights' clear water: the
    silt of Cook Inlet and the brown and black pieces of its photos (#299)."""
    col = _blur(numpy.asarray(rgb, numpy.float32),
                COLOUR_SIGMA_M / metres_per_px)
    brown = _smooth((col[..., 0] - col[..., 1]) / BROWN_G_R + 1)
    dark = 1 - _smooth((col @ LUMA - BROWN_DARK[0])
                       / (BROWN_DARK[1] - BROWN_DARK[0]))
    # nearly black: deep, or no photo (as in the reference, REF_DARK_L)
    black = 1 - _smooth((col @ LUMA - REF_DARK_L[0])
                        / (REF_DARK_L[1] - REF_DARK_L[0]))
    return ((1 - brown * dark) * (1 - black)).astype(numpy.float32)


def _gauss(a, sigma_px):
    """a (n, n[, k]) float, Gaussian blur of sigma_px along both axes
    (edges reflected), in float: _blur's 8 bits are too coarse for
    weights."""
    a = numpy.asarray(a, numpy.float32)
    if sigma_px < 0.5:
        return a
    r = int(math.ceil(3 * sigma_px))
    k = numpy.exp(-0.5 * (numpy.arange(-r, r + 1) / sigma_px) ** 2)
    k = (k / k.sum()).astype(numpy.float32)
    for axis in (0, 1):
        r_ax = min(r, a.shape[axis] - 1)
        pad = [(r_ax, r_ax) if i == axis else (0, 0) for i in range(a.ndim)]
        p = numpy.pad(a, pad, mode="reflect")
        kk = k[r - r_ax:r + r_ax + 1]
        kk = kk / kk.sum()
        out = numpy.zeros_like(a)
        n = a.shape[axis]
        for (i, kv) in enumerate(kk):
            out += kv * numpy.take(p, numpy.arange(i, i + n), axis=axis)
        a = out
    return a


def shallow_colours(rgb, xp, depth_w, lighter, clear, metres_per_px):
    """The colour (n, n, 3) the fade goes toward: X-Plane's (xp), but
    the clear photo's around (FILL_SIGMA_M, FILL_SHARE) where the photo is
    light grey-white (FILL_L, FILL_SAT): a white strip, a cloud or a
    grey placeholder over a reef. Other water keeps xp: dark or blue
    water ETOPO calls shallow would take the reef's colour, a halo around
    an island (+18-065)."""
    xp = numpy.asarray(xp, numpy.float32)
    rgb = numpy.asarray(rgb, numpy.float32)
    keep = lighter if depth_w is None else numpy.maximum(lighter, 1 - depth_w)
    col = _blur(rgb, COLOUR_SIGMA_M / metres_per_px)
    (mx, mn) = (col.max(axis=-1), col.min(axis=-1))
    sat = (mx - mn) / numpy.maximum(mx, 1.0)
    white = (_smooth((col @ LUMA - FILL_L[0]) / (FILL_L[1] - FILL_L[0]))
             * (1 - _smooth((sat - FILL_SAT[0])
                            / (FILL_SAT[1] - FILL_SAT[0]))))
    unclear = keep * white * (1 - clear)
    if not (unclear > 0.01).any():
        return xp
    good = keep * clear
    sigma = FILL_SIGMA_M / metres_per_px
    den = _gauss(good, sigma)
    num = _gauss(rgb * good[..., None], sigma)
    fill = num / numpy.maximum(den, 1e-6)[..., None]
    conf = _smooth(den / FILL_SHARE)[..., None]
    target = conf * fill + (1 - conf) * xp
    # s = 1 - keep * clear (shallow_weights): the share of it that is the
    # photo's own unclear water goes toward target, the rest toward xp
    s = 1 - keep * clear
    u = numpy.clip(unclear / numpy.maximum(s, 1e-6), 0, 1)[..., None]
    return (u * target + (1 - u) * xp).astype(numpy.float32)


def shallow_weights(depth_w, lighter, clear):
    """Fade weights (0 photo, 1 X-Plane's colour) of the sea's shallows:
    shallow by ETOPO (depth_w, or None) or by the photo (lighter), and of
    a clear water's colour."""
    keep = lighter if depth_w is None else numpy.maximum(lighter, 1 - depth_w)
    return (1 - keep * clear).astype(numpy.float32)


def structure(ref3, n, metres_per_px):
    """(n, n) in 0..1: how far the reference (3 x 3, as in reference_weights)
    shows a bottom with a pattern of its own there (EVEN_L), or 0: even water."""
    from PIL import Image
    m = min(n, int(math.ceil(3 * (REF_COLOUR_M + EVEN_SIGMA_M)
                             / metres_per_px)) + 2)
    light = numpy.asarray(ref3.convert("RGB").resize(
        (3 * n, 3 * n), Image.Resampling.BICUBIC).crop(
            (n - m, n - m, 2 * n + m, 2 * n + m)), numpy.float32) @ LUMA
    light = _gauss(light, REF_COLOUR_M / metres_per_px)
    sigma = EVEN_SIGMA_M / metres_per_px
    mean = _gauss(light, sigma)
    var = _gauss(light * light, sigma) - mean * mean
    sd = numpy.sqrt(numpy.maximum(var, 0))[m:m + n, m:m + n]
    bright = mean[m:m + n, m:m + n] - EVEN_BRIGHT_L[0]
    return numpy.maximum(
        _smooth((sd - EVEN_L[0]) / (EVEN_L[1] - EVEN_L[0])),
        _smooth(bright / (EVEN_BRIGHT_L[1] - EVEN_BRIGHT_L[0]))).astype(
            numpy.float32)


def white_sand(rgb, ref, metres_per_px):
    """(n, n) in 0..1: as light as dry sand in the photo and in the
    reference's colour ref (#308), whatever ETOPO says: it has parts of
    Tarawa's sand flats deep."""
    photo = _gauss(rgb, REF_COLOUR_M / metres_per_px) @ LUMA
    t = numpy.minimum(photo, ref @ LUMA)
    # bright turquoise is water, the reference's (the Bahamas' banks)
    (mx, mn) = (ref.max(axis=-1), ref.min(axis=-1))
    grey = 1 - _smooth(((mx - mn) / numpy.maximum(mx, 1.0) - CLEAR_SAT[0])
                       / (CLEAR_SAT[1] - CLEAR_SAT[0]))
    return (grey * _smooth((t - WHITE_SAND_L[0]) / (
        WHITE_SAND_L[1] - WHITE_SAND_L[0]))).astype(numpy.float32)


def reference_weights(ref3, xp, depth_w, metres_per_px, seen_only=False):
    """(keep, colour) on the n x n grid of xp: where the sea shows its
    bottom by the reference (0..1) and the reference's colour there. ref3:
    the reference of the texture and its 8 neighbours (PIL, 3 x 3), so the
    smoothing goes on across the texture's edge and both sides agree.
    seen_only: what ETOPO calls shallow does not count by itself."""
    from PIL import Image
    n = xp.shape[0]
    m = min(n, int(math.ceil(3 * (REF_COLOUR_M + REF_SIGMA_M)
                             / metres_per_px)) + 2)
    box = (n - m, n - m, 2 * n + m, 2 * n + m)
    ref = numpy.asarray(ref3.convert("RGB").resize(
        (3 * n, 3 * n), Image.Resampling.BICUBIC).crop(box), numpy.float32)
    ref = _gauss(ref, REF_COLOUR_M / metres_per_px)
    wide = _gauss(ref, REF_SIGMA_M / metres_per_px)
    around = numpy.pad(numpy.asarray(xp, numpy.float32),
                       ((m, m), (m, m), (0, 0)), mode="edge")
    (lighter, clear) = photo_weights(wide, around, metres_per_px)
    inner = (slice(m, m + n), slice(m, m + n))
    keep = lighter[inner]
    if depth_w is not None and not seen_only:
        bright = _smooth(((wide @ LUMA)[inner] - REF_DARK_L[0])
                         / (REF_DARK_L[1] - REF_DARK_L[0]))
        mud = _smooth(((wide[..., 1] - wide[..., 2])[inner] - REF_MUD[0])
                      / (REF_MUD[1] - REF_MUD[0]))
        mud *= _smooth(((wide @ LUMA)[inner] - REF_MUD_L[0])
                       / (REF_MUD_L[1] - REF_MUD_L[0]))
        bright = numpy.maximum(bright, mud)
        keep = numpy.maximum(keep, (1 - depth_w) * bright)
        hue = (wide[..., 1] - wide[..., 2])[inner]
        light = (wide @ LUMA)[inner]
        keep = numpy.maximum(keep, _smooth(
            (hue - REF_GREEN[0]) / (REF_GREEN[1] - REF_GREEN[0])) * _smooth(
                (light - REF_GREEN_L[0]) / (REF_GREEN_L[1] - REF_GREEN_L[0])))
        bank = (1 - depth_w) * _smooth(
            (hue - MUD_BANK[0]) / (MUD_BANK[1] - MUD_BANK[0]))
        return ((keep * numpy.maximum(clear[inner], bank)).astype(
            numpy.float32), ref[inner])
    return ((keep * clear[inner]).astype(numpy.float32), ref[inner])


def photo_agrees(rgb, ref, metres_per_px):
    """(n, n) in 0..1: how far the photo has the reference's colour."""
    import O4_Colour_Field as CF
    sigma = AGREE_SIGMA_M / metres_per_px
    d = CF.to_lab(_gauss(rgb, sigma)) - CF.to_lab(_gauss(ref, sigma))
    d = numpy.sqrt((d * d).sum(axis=-1))
    return (1 - _smooth((d - AGREE_LAB[0]) / (AGREE_LAB[1] - AGREE_LAB[0]))
            ).astype(numpy.float32)


def depth_weights(tile_lat, tile_lon, lat, lon):
    """Weights (len(lat) x len(lon), float32; 0 photo, 1 X-Plane's colour)
    from the sea depth at those latitudes and longitudes, or None (the
    setting off, or no depth for the tile)."""
    depth = depths(tile_lat, tile_lon, lat, lon)
    if depth is None:
        return None
    t = numpy.clip((depth - DEPTH_PHOTO) / (DEPTH_XP - DEPTH_PHOTO), 0, 1)
    return (t * t * (3 - 2 * t)).astype(numpy.float32)


def depths(tile_lat, tile_lon, lat, lon):
    """ETOPO's depths (m, > 0 under the sea; len(lat) x len(lon)) at those
    latitudes and longitudes, or None (the setting off, or no depth)."""
    if not sea_depth_fade:
        return None
    g = _grid(tile_lat, tile_lon, "its textures over the sea are not"
              " converted, the tile is to be built again.")
    if g is None:
        # Fading by the distance to the shore alone gave the tile another
        # sea colour than its neighbours' while ETOPO was down: the
        # conversion fails instead, as colour_field's without its
        # reference, and the tile is built again (#246).
        raise OSError("no sea depth (ETOPO) for tile "
                      + FNAMES.short_latlon(tile_lat, tile_lon))
    (a, b) = g
    (h, w) = a.shape
    c = numpy.clip((lon - b[0]) / (b[2] - b[0]) * w - 0.5, 0, w - 1.000001)
    r = numpy.clip((b[3] - lat) / (b[3] - b[1]) * h - 0.5, 0, h - 1.000001)
    (c0, r0) = (c.astype(int), r.astype(int))
    (fc, fr) = ((c - c0)[None, :], (r - r0)[:, None])
    top = a[r0][:, c0] * (1 - fc) + a[r0][:, c0 + 1] * fc
    bottom = a[r0 + 1][:, c0] * (1 - fc) + a[r0 + 1][:, c0 + 1] * fc
    return -(top * (1 - fr) + bottom * fr)
