"""One colour across textures: a smooth correction toward a reference (#180).

GO2 mosaics captures of different dates and processing: textures of one
tile differ in tint (purple, olive, lavender side by side on +66+014's
Saltfjellet) and many have a blue cast (+66+014: B-R +8 against
Sentinel-2's -8 on 60 textures, green the same; "minty" forest floors and
slopes in X-Plane, the user's flight of 2026-12-11). A cloudless Sentinel-2
mosaic (EOX s2cloudless) has one calibrated colour everywhere, but only
10 m pixels. So each texture keeps its own detail and takes the
reference's colour at a coarse scale: in BLOCKS x BLOCKS blocks the
difference reference - own (CIE Lab, block medians) is smoothed and added.

Measured on lab +66+014 (359 textures, tools/eval_colour_field.py):
patchwork (block colour against the reference, tile mean removed) 14.8 ->
8.1, the jump across texture borders (above the jump inside textures) 3.9
-> 1.4, cast B-R +1.6 -> -8.0 (reference -8.2). Corrected on its own a
texture did not land on the same colour as its neighbour at their border:
the smoothing and the enlargement ran out at the edge, and steps of 11-13
levels showed as straight lines on smooth lake water (Langvatnet, flown
2026-12-12; the photo there is continuous). So the correction is worked
out on the texture and its 8 neighbours (their cached JPGs, the reference
mosaic around): neighbours get the same correction along their edge.

Choices, each from what went wrong without it (+66+014, 2026-12-11):
- block medians, and blocks white in either image left out (filled from
  the ground around): with means, the reference's late-snow patches and
  the own image's clouds made grey haze on summer ground;
- lightness at LIGHT_SHARE and smoother (LIGHT_SIGMA): the own image's
  cloud shadows were lifted into haze at full share; colour (a, b) is
  taken whole, it is what the cast is. Half the lightness (until #294)
  left pale captures as squares in Papua's forest and Dubai's desert;
- bright pixels without colour of their own keep it (PROTECT_L,
  PROTECT_C): snow turned cream where the ground's shift toward yellow was
  applied to it. Bright sand is not snow: protected too, a pale capture
  stayed a square among darker dunes (Dubai, 2026-12-30, #294);
- blocks that differ by more than a tint are left out (CONTENT_C,
  CONTENT_L): Storglomvatnet's shore turned orange where GO2 has water and
  Sentinel-2 the reservoir's dry bank (b +37 on the water).
"""
import math

import numpy
from PIL import Image

BLOCKS = 16  # blocks per texture side (a ZL16 texture: ~250 m at 66 N)
STAT_PX = 256  # the size both images are compared at
WORK_PX = 1024  # the size the correction is worked out at per pixel
COLOUR_SIGMA = 0.7  # blocks
LIGHT_SIGMA = 1.0  # blocks
LIGHT_SHARE = 0.8
WHITE_L = 72.0  # a block this light with chroma below WHITE_C is snow,
WHITE_C = 12.0  # ice or cloud: no colour to compare
# a block whose difference is larger is other ground, not another tint
# (a reservoir at another level, a moved river bank, a field ploughed):
# on +66+014, 1.4% of the blocks above CONTENT_C, ~2% above CONTENT_L
CONTENT_C = 25.0
CONTENT_L = 35.0
PROTECT_L = 92.0  # pixels this light keep their colour; full correction
PROTECT_RANGE = 25.0  # at PROTECT_L - PROTECT_RANGE and darker
PROTECT_C = (12.0, 20.0)  # chroma: snow, ice and cloud to the first, ground
# of its own colour from the second (corrected however light it is)

# Pale desert is white by WHITE_L and WHITE_C too: around Luxor the pale
# captures stayed lilac and white squares among the ochre ones (2026-12-31,
# #300). Where the reference shows light ground with a colour of its own
# (lightness and chroma: not at the first, wholly at the second) nothing is
# taken for snow, and a pale capture may differ from it by SAND_C.
SAND_L = (52.0, 60.0)
SAND_C_REF = (14.0, 20.0)
SAND_C = 45.0
SAND_WHITE_L = (92.0, 98.0)  # a cloud there still keeps its white

# An ice cap is one white in the reference and a patchwork of tints in the
# photos: green, red, purple, grey squares at Ilulissat, brown and lilac
# columns at Narsarsuaq (2026-12-31, #297). Its blocks are brought to one
# snow colour by a gain per channel, as an exposure would: rock, crevasses
# and melt lakes keep their contrast to the ice.
ICE_RGB = (240.0, 245.0, 249.0)
ICE_REF = 248  # all channels: ice without detail in the reference
ICE_SHARE = 0.95  # of a block's pixels
ICE_WIDE = (0.5, 0.8)  # share of ice around (sigma ICE_WIDE_SIGMA blocks):
ICE_WIDE_SIGMA = 3.0  # nothing below the first (a snow patch, a single firn
# field), all from the second, blocks with a melt lake in the reference too
ICE_MIN_L = 20.0  # darker blocks are something else
ICE_MAX_C = 45.0  # more colour than that: a melt lake
ICE_SIGMA = 0.7  # blocks
ICE_ROCK = (0.35, 0.65)  # lightness against the ice around: rock keeps its own

# The smoothing runs on into the neighbours only as far as the photo does:
# where the difference to the reference jumps across a texture's edge (Lab,
# median along it; wholly joined to the first, apart from the second) the
# neighbour is another capture, and each side gets its own correction.
# Mixed, a pale Arc@ texture among darker ones in Idaho kept a light rim and
# darkened the ones around it (2027-01-02, #310).
CAPTURE_JUMP = (10.0, 18.0)
CONTENT_L_MOST = 60.0  # a texture's own tone, left out of CONTENT_L up to this

_M = numpy.array([[0.4124, 0.3576, 0.1805], [0.2126, 0.7152, 0.0722],
                  [0.0193, 0.1192, 0.9505]], dtype=numpy.float32)
_MI = numpy.array([[3.2406, -1.5372, -0.4986], [-0.9689, 1.8758, 0.0415],
                   [0.0557, -0.2040, 1.0570]], dtype=numpy.float32)
_WHITE = numpy.array([0.95047, 1.0, 1.08883], dtype=numpy.float32)


def to_lab(rgb):
    """sRGB (..., 3, 0-255) -> CIE Lab (D65), float32."""
    c = numpy.asarray(rgb, dtype=numpy.float32) / 255
    c = numpy.where(c > 0.04045, ((c + 0.055) / 1.055) ** 2.4, c / 12.92)
    xyz = c @ _M.T / _WHITE
    f = numpy.where(xyz > 0.008856, numpy.cbrt(xyz), 7.787 * xyz + 16 / 116)
    return numpy.stack([116 * f[..., 1] - 16, 500 * (f[..., 0] - f[..., 1]),
                        200 * (f[..., 1] - f[..., 2])], axis=-1)


def from_lab(lab):
    """CIE Lab -> sRGB float32 (0-255, not clipped)."""
    lab = numpy.asarray(lab, dtype=numpy.float32)
    fy = (lab[..., 0] + 16) / 116
    f = numpy.stack([fy + lab[..., 1] / 500, fy, fy - lab[..., 2] / 200],
                    axis=-1)
    xyz = numpy.where(f > 0.2069, f ** 3, (f - 16 / 116) / 7.787) * _WHITE
    c = numpy.clip(xyz @ _MI.T, 0, None)
    c = numpy.where(c > 0.0031308, 1.055 * c ** (1 / 2.4) - 0.055, 12.92 * c)
    return c * 255


def block_medians(lab, blocks=BLOCKS):
    """(blocks, blocks, 3) medians of a square Lab image's blocks."""
    n = lab.shape[0] // blocks
    a = lab[:n * blocks, :n * blocks].reshape(blocks, n, blocks, n, 3)
    a = a.transpose(0, 2, 1, 3, 4).reshape(blocks, blocks, n * n, 3)
    return numpy.median(a, axis=2)


def _blur(a, sigma):
    """a (2D) under a Gaussian of sigma cells; edges repeat."""
    r = max(1, int(3 * sigma))
    x = numpy.arange(-r, r + 1, dtype=numpy.float32)
    k = numpy.exp(-0.5 * (x / sigma) ** 2)
    k /= k.sum()
    a = numpy.pad(a, r, mode="edge")
    a = numpy.apply_along_axis(lambda v: numpy.convolve(v, k, "valid"), 0, a)
    return numpy.apply_along_axis(lambda v: numpy.convolve(v, k, "valid"), 1,
                                  a)


def _fill(diff, weight, sigma):
    """diff smoothed over the cells with weight, the others filled in from
    ever wider neighbourhoods (normalised convolution); 0 where nothing
    is near."""
    out = numpy.zeros_like(diff)
    filled = numpy.zeros(weight.shape, dtype=bool)
    for s in (sigma, 2 * sigma, 4 * sigma, 8 * sigma):
        bw = _blur(weight, s)
        bd = _blur(diff * weight, s)
        ok = (bw > 0.05) & ~filled
        out[ok] = bd[ok] / bw[ok]
        filled |= ok
    return out


def _white(b):
    return (b[..., 0] > WHITE_L) & (numpy.hypot(b[..., 1], b[..., 2]) < WHITE_C)


def sand(br):
    """How far (0..1) the reference's blocks (Lab) are light ground with a
    colour of its own: desert, dunes, bare fields (#300)."""
    chroma = numpy.hypot(br[..., 1], br[..., 2])
    return (numpy.clip((br[..., 0] - SAND_L[0]) / (SAND_L[1] - SAND_L[0]),
                       0, 1)
            * numpy.clip((chroma - SAND_C_REF[0])
                         / (SAND_C_REF[1] - SAND_C_REF[0]), 0, 1))


def correction(own_lab, ref_lab):
    """(BLOCKS, BLOCKS, 3) Lab correction for own from ref (both square
    Lab images of the same ground); None if no block can be compared (all
    snow, ice, cloud or other ground)."""
    return correction_blocks(block_medians(own_lab), block_medians(ref_lab))


def _comparable(bo, br):
    """(diff, weight): br - bo of block medians, and the blocks it means a
    tint in (1), not snow, cloud, other ground or nothing known (0). Their
    lightness is compared with BLOCKS x BLOCKS medians: a whole texture may
    be far paler than the reference (#310)."""
    known = numpy.isfinite(bo).all(axis=-1)
    diff = numpy.where(known[..., None], br - bo, 0)
    bo = numpy.where(known[..., None], bo, 0)
    pale = sand(br) >= 0.5
    weight = (known & (~_white(bo) | pale) & ~_white(br)
              & (numpy.hypot(diff[..., 1], diff[..., 2])
                 <= numpy.where(pale, SAND_C, CONTENT_C))
              )
    n = BLOCKS
    for r in range(0, bo.shape[0], n):
        for c in range(0, bo.shape[1], n):
            part = (slice(r, r + n), slice(c, c + n))
            d = diff[part][..., 0]
            tone = float(numpy.median(d[weight[part]])) if (
                weight[part].mean() >= 0.5) else 0.0
            weight[part] &= ((numpy.abs(d - tone) <= CONTENT_L)
                             & (numpy.abs(d) <= (CONTENT_L_MOST if tone
                                                 else CONTENT_L)))
    return diff, weight.astype(numpy.float32)


def joined(diff, weight):
    """(3, 3) in 0..1: how far each of the nine textures (3 BLOCKS a side)
    goes on from the middle one, by the jump of diff across their shared edge
    (CAPTURE_JUMP); a corner one as far as the two beside it. The same from
    both sides of an edge."""
    n = BLOCKS
    out = numpy.ones((3, 3), numpy.float32)
    edges = {(0, 1): ((n, slice(n, 2 * n)), (n - 1, slice(n, 2 * n))),
             (2, 1): ((2 * n - 1, slice(n, 2 * n)), (2 * n, slice(n, 2 * n))),
             (1, 0): ((slice(n, 2 * n), n), (slice(n, 2 * n), n - 1)),
             (1, 2): ((slice(n, 2 * n), 2 * n - 1), (slice(n, 2 * n), 2 * n))}
    for (place, (own, other)) in edges.items():
        ok = (weight[own] > 0) & (weight[other] > 0)
        if ok.sum() < n // 4:
            continue
        jump = numpy.median((diff[own] - diff[other])[ok], axis=0)
        t = numpy.clip((numpy.sqrt((jump * jump).sum()) - CAPTURE_JUMP[0])
                       / (CAPTURE_JUMP[1] - CAPTURE_JUMP[0]), 0, 1)
        out[place] = 1 - t * t * (3 - 2 * t)
    for (r, c) in ((0, 0), (0, 2), (2, 0), (2, 2)):
        out[r, c] = min(out[r, 1], out[1, c])
    return out


def correction_blocks(bo, br):
    """correction from block medians (own, reference: (n, n, 3) Lab, any
    n); own blocks that are NaN (a neighbour texture not on disk) are left
    out like snow and filled from the ground around."""
    (diff, weight) = _comparable(bo, br)
    share = LIGHT_SHARE + (1 - LIGHT_SHARE) * sand(br)
    tone = 0.0
    if weight.shape == (3 * BLOCKS, 3 * BLOCKS):
        near = joined(diff, weight)
        n = BLOCKS
        own = weight[n:2 * n, n:2 * n] > 0
        if own.any():
            # a capture of its own takes its whole tone: a fifth of 32 L left
            # was still a square
            apart = 1 - float(near[[0, 2, 1, 1], [1, 1, 0, 2]].mean())
            tone = apart * float(numpy.median(
                diff[n:2 * n, n:2 * n, 0][own]))
            weight = weight * numpy.kron(near, numpy.ones((n, n),
                                                          numpy.float32))
    if not weight.any():
        return None
    out = numpy.stack([
        _fill(diff[..., 0], weight, LIGHT_SIGMA) * share + tone * (1 - share),
        _fill(diff[..., 1], weight, COLOUR_SIGMA),
        _fill(diff[..., 2], weight, COLOUR_SIGMA)], axis=-1)
    return out


def ice_gain(bo, ice):
    """(log gain (n, n, 3), strength (n, n), ice lightness (n, n)) that
    brings the ice blocks to ICE_RGB, or None without ice. bo: own block
    medians (Lab, NaN unknown); ice: share of each block that is white
    without detail in the reference."""
    known = numpy.isfinite(bo).all(axis=-1)
    bo = numpy.where(known[..., None], bo, 0)
    wide = _blur(ice.astype(numpy.float32), ICE_WIDE_SIGMA)
    weight = (known & (ice >= ICE_SHARE) & (wide >= ICE_WIDE[0])
              & (bo[..., 0] >= ICE_MIN_L)
              & (numpy.hypot(bo[..., 1], bo[..., 2]) <= ICE_MAX_C)
              ).astype(numpy.float32)
    if not weight.any():
        return None
    gain = numpy.log(numpy.array(ICE_RGB, dtype=numpy.float32)
                     / numpy.clip(from_lab(bo), 25, 255))
    gain = numpy.stack([_fill(gain[..., k], weight, ICE_SIGMA)
                        for k in range(3)], axis=-1)
    strength = numpy.clip((wide - ICE_WIDE[0]) / (ICE_WIDE[1] - ICE_WIDE[0]),
                          0, 1)
    return gain, strength, _fill(bo[..., 0], weight, ICE_SIGMA)


def _enlarge(a, size):
    return numpy.asarray(Image.fromarray(a.astype(numpy.float32), "F").resize(
        (size, size), Image.Resampling.BICUBIC))


def _stat_blocks(image):
    """BLOCKS x BLOCKS Lab block medians of an image (any size)."""
    return block_medians(to_lab(image.convert("RGB").resize(
        (STAT_PX, STAT_PX), Image.Resampling.BOX)))


def apply(image, reference, neighbours=None, ice=False, share=(1, 1)):
    """image (RGB, square) with its colours toward reference's (an RGB
    image of the same ground, any size), or None if nothing could be
    compared. The correction is worked out at WORK_PX per pixel (bright
    pixels protected) and its RGB difference enlarged to image's size:
    the result keeps every pixel of image's detail.

    With neighbours ({(dx, dy): image or None} for the 8 textures around,
    dy down) reference is the 3 x 3 mosaic around the texture, and the
    correction is worked out on all nine: neighbours then have the same
    one along their shared edge (#180 corrected on its own left steps of
    11-13 levels at texture borders, seen as straight lines on smooth
    lake water, Langvatnet 2026-12-12). ice: level ice caps too (#297).
    share: how much of the correction the top and the bottom row take."""
    size = image.size[0]
    work_px = min(WORK_PX, size)
    levelled = None
    if neighbours is None:
        ref = to_lab(reference.convert("RGB").resize(
            (STAT_PX, STAT_PX), Image.Resampling.BICUBIC))
        corr = correction(to_lab(image.resize((STAT_PX, STAT_PX),
                                              Image.Resampling.BOX)), ref)
        if corr is None:
            return None
        up = numpy.stack([_enlarge(corr[..., k], work_px) for k in range(3)],
                         axis=-1)
        desert = _enlarge(sand(block_medians(ref)), work_px)
    else:
        n = BLOCKS
        bo = numpy.full((3 * n, 3 * n, 3), numpy.nan, numpy.float32)
        for dy in (-1, 0, 1):
            for dx in (-1, 0, 1):
                im = image if (dx, dy) == (0, 0) else neighbours.get((dx, dy))
                if im is not None:
                    bo[(dy + 1) * n:(dy + 2) * n,
                       (dx + 1) * n:(dx + 2) * n] = _stat_blocks(im)
        ref = numpy.asarray(reference.convert("RGB").resize(
            (3 * STAT_PX, 3 * STAT_PX), Image.Resampling.BICUBIC))
        br = block_medians(to_lab(ref), 3 * n)
        corr = correction_blocks(bo, br)
        if ice:
            s = STAT_PX // n
            white = (ref.min(axis=2) >= ICE_REF).reshape(3 * n, s, 3 * n, s)
            levelled = ice_gain(bo, white.mean(axis=(1, 3)))
        if corr is None:
            if levelled is None:
                return None
            corr = numpy.zeros_like(bo)
        # the texture's blocks and one of each neighbour around: the
        # enlargement at the edge runs toward the neighbour's own value
        b = work_px // n

        def per_pixel(a):
            return _enlarge(a[n - 1:2 * n + 1, n - 1:2 * n + 1],
                            (n + 2) * b)[b:-b, b:-b]

        up = numpy.stack([per_pixel(corr[..., k]) for k in range(3)], axis=-1)
        desert = per_pixel(sand(br))
    work_rgb = numpy.asarray(
        image.resize((work_px, work_px), Image.Resampling.BOX),
        dtype=numpy.float32)
    work = to_lab(work_rgb)
    chroma = numpy.hypot(work[..., 1], work[..., 2])
    keep = numpy.maximum(
        numpy.clip((PROTECT_L - work[..., 0]) / PROTECT_RANGE, 0, 1),
        numpy.clip((chroma - PROTECT_C[0]) / (PROTECT_C[1] - PROTECT_C[0]),
                   0, 1))
    keep = numpy.maximum(keep, desert.clip(0, 1) * numpy.clip(
        (SAND_WHITE_L[1] - work[..., 0]) / (SAND_WHITE_L[1] - SAND_WHITE_L[0]),
        0, 1))
    if levelled is not None:
        (gain, strength, ice_l) = levelled
        strength = per_pixel(strength).clip(0, 1)
        up = up * (1 - strength[..., None])
        # a pixel much darker than the ice around it is rock or shadow
        ratio = work[..., 0] / numpy.maximum(per_pixel(ice_l), 1)
        strength = strength * numpy.clip(
            (ratio - ICE_ROCK[0]) / (ICE_ROCK[1] - ICE_ROCK[0]), 0, 1)
        gain = numpy.stack([per_pixel(gain[..., k]) for k in range(3)],
                           axis=-1)
        work = to_lab((work_rgb * numpy.exp(gain * strength[..., None]))
                      .clip(0, 255))
    delta = from_lab(work + up * keep[..., None]) - work_rgb
    if min(share) < 1:
        delta *= numpy.linspace(share[0], share[1], work_px,
                                dtype=numpy.float32)[:, None, None]
    out = numpy.asarray(image, dtype=numpy.float32)
    for k in range(3):
        d = delta[..., k] if work_px == size else _enlarge(delta[..., k], size)
        out[..., k] += d
    return Image.fromarray(out.clip(0, 255).round().astype(numpy.uint8))


################################################################################
# Lake fade (#181): on inland water X-Plane draws the texture over its own
# water (the _water_overlay terrains), so whatever the photo shows there is
# seen: GO2's capture pieces as straight-edged quads (Langvatnet, flown
# 2026-12-12), "(c) Google" placeholder pieces, cloud shadows. The photo
# carries no detail worth keeping away from the shore, so there it is
# replaced by the reference's water colour (continuous across textures,
# cloudless); near the shore the photo's shallows and beaches stay.

# {tile "+66+014": (N, 3, 2) lon, lat of its inland water triangles}, set
# by step 3's DSF build (which reads the mesh anyway) before any texture of
# that step is converted, dropped at the end of the step
inland_water = {}
# {tile: [rings]}: the lakes that reach over its border, whole, from step 1's
# OSM shapes, largest first; a tile without an entry does not know them (#284)
border_water = {}
# {tile: (N, 3, 2) float32 lon, lat of all its water triangles, sea and
# inland}: which pieces of a texture are land (#189)
all_water = {}
# {tile: the highest mesh node (m)}: where snow is possible (#191)
max_altitude = {}
# {tile: (HEIGHT_CELLS, HEIGHT_CELLS) float32, the mean height (m) of the
# mesh nodes in each cell, row 0 in the south, nan where it has none}: how
# much relief a texture has (#292)
heights = {}
HEIGHT_CELLS = 500
# {tile: ((N, 3, 2) lon, lat of the water triangles drawn like the sea, which
# lakes over max_area are too, (N,) bool: LAKE_LEVEL_M or more off sea level)}
# of the tiles that have such a lake (#301)
big_lakes = {}
LAKE_LEVEL_M = 5.0


def set_inland_water(key, node_coords, tri_idx, tri_types):
    """Keeps the triangles of type 1 (inland water, drawn as X-Plane water
    with the photo over it) of a mesh read by the DSF build."""
    idx = numpy.asarray(tri_idx).reshape(-1, 3)[numpy.asarray(tri_types) == 1]
    nc = numpy.asarray(node_coords)
    inland_water[key] = numpy.stack([nc[5 * idx], nc[5 * idx + 1]], axis=-1)
    idx = numpy.asarray(tri_idx).reshape(-1, 3)[numpy.asarray(tri_types) > 0]
    all_water[key] = numpy.stack([nc[5 * idx], nc[5 * idx + 1]],
                                 axis=-1).astype(numpy.float32)
    idx = numpy.asarray(tri_idx).reshape(-1, 3)[numpy.asarray(tri_types) > 1]
    big_lakes.pop(key, None)
    high = numpy.abs(nc[5 * idx + 2]).min(axis=1) >= LAKE_LEVEL_M
    if high.any():
        big_lakes[key] = (numpy.stack([nc[5 * idx], nc[5 * idx + 1]],
                                      axis=-1), high)
    if len(nc) >= 5:
        max_altitude[key] = float(nc[2::5].max())
        heights[key] = _height_grid(key, nc)


def _height_grid(key, nc):
    n = HEIGHT_CELLS
    try:
        (lat, lon) = (int(key[:3]), int(key[3:]))
    except ValueError:
        return None
    col = numpy.clip(((nc[0::5] - lon) * n).astype(numpy.int64), 0, n - 1)
    row = numpy.clip(((nc[1::5] - lat) * n).astype(numpy.int64), 0, n - 1)
    cell = row * n + col
    count = numpy.bincount(cell, minlength=n * n)
    total = numpy.bincount(cell, weights=nc[2::5], minlength=n * n)
    grid = numpy.full(n * n, numpy.nan, dtype=numpy.float32)
    grid[count > 0] = total[count > 0] / count[count > 0]
    return grid.reshape(n, n)


def relief(key, til_x_left, til_y_top, zoomlevel, span=16):
    """Height range (5th to 95th percentile of the mesh's cells) of the span
    x span tiles from (til_x_left, til_y_top), as a share of their width;
    None when the mesh is not known or has too little of it there (#292)."""
    grid = heights.get(key)
    if grid is None:
        return None
    (n, tiles) = (HEIGHT_CELLS, 2.0 ** zoomlevel)
    (lat, lon) = (int(key[:3]), int(key[3:]))

    def lat_of(y):
        return math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * y / tiles))))

    def cells(a, b):
        return (max(0, math.floor(a * n)), min(n, math.ceil(b * n)))
    (r0, r1) = cells(lat_of(til_y_top + span) - lat, lat_of(til_y_top) - lat)
    (c0, c1) = cells(til_x_left / tiles * 360 - 180 - lon,
                     (til_x_left + span) / tiles * 360 - 180 - lon)
    if r0 >= r1 or c0 >= c1:
        return None
    h = grid[r0:r1, c0:c1]
    h = h[~numpy.isnan(h)]
    if h.size < 8:
        return None
    width = (40075016.7 / tiles * span
             * math.cos(math.radians(lat_of(til_y_top + span / 2))))
    (low, high) = numpy.percentile(h, (5, 95))
    return float(high - low) / width


def set_border_water(lat, lon, polygons):
    """Keeps step 1's lakes over the border of tile (lat, lon) (its
    polygons are tile-relative); None: not known."""
    key = "{:+03d}{:+04d}".format(lat, lon)
    if polygons is None:
        border_water.pop(key, None)
        return
    border_water[key] = [
        [numpy.asarray(ring.coords, dtype=float)[:, :2] + (lon, lat)
         for ring in [p.exterior] + list(p.interiors)]
        # largest first: a lake on an island is drawn after the island
        for p in sorted(polygons, key=lambda p: -abs(
            _ring_area(p.exterior.coords)))]


def _ring_area(coords):
    a = numpy.asarray(coords, dtype=float)
    return 0.5 * float((a[:-1, 0] * a[1:, 1] - a[1:, 0] * a[:-1, 1]).sum())


SHORE_KEEP_M = 40.0  # the photo stays whole this far from the shore,
SHORE_FADE_M = 200.0  # and is gone this much farther out (80 m showed
# the straight line where an OSM lake meets a delta mapped as land)
WATER_SIGMA_M = 120.0  # the reference's water, smoothed (its 10 m pixels)
WATER_WIDE_M = 1000.0  # and held within WATER_HOLD of its colour at this
WATER_HOLD = 5.0  # scale: s2cloudless lakes carry haze blobs and mountain
# shadows of a few 100 m. Both on the 3x3 reference pieces around the
# texture, so that textures side by side get the same water (a hold on each
# texture's own median showed their borders on the lake).
KEEP_M = 15.0  # the photo stays where it is lighter than the water
KEEP_L = (18.0, 28.0)  # colour by these (L): sand bars and beaches inside
# the OSM water. A local spread test kept GO2's capture edges as thin lines
# (they spread as much as sand); capture pieces, "(c) Google" placeholders
# and cloud shadows are not that much lighter. At 10-18 sediment and
# shallows at a delta's mouth stayed as light blotches floating in the
# faded lake (+66+013, 2026-12-12); emerged sand bars are 25-40 lighter.
# Ice in a spring photo is far lighter than any sand bar and stayed: white
# lakes in green forest (+48-058, #306). It is this light and grey (CIE Lab),
# and the reference's ground there as dark as the water (sand is not).
LAKE_ICE_L = 45.0
LAKE_ICE_C = 16.0
LAKE_ICE_REF = 15.0  # lighter than the water, at most
LAKE_ICE_SHORE_M = 15.0  # OSM's shore is this far off


def _raster_px(lonlat, til_x_left, til_y_top, zoomlevel, scale):
    """(x, y) of points (..., 2) lon, lat in a raster of scale pixels per
    tile from (til_x_left, til_y_top)."""
    n = 2.0 ** zoomlevel
    px = (lonlat[..., 0] / 360 + 0.5) * n - til_x_left
    lat = numpy.radians(lonlat[..., 1])
    py = (1 - numpy.log(numpy.tan(lat) + 1 / numpy.cos(lat)) / numpy.pi) / 2 \
        * n - til_y_top
    return (px * scale, py * scale)


def polygon_raster(polygons, til_x_left, til_y_top, zoomlevel, size, span=16):
    """(size, size) float32, 1 on polygons (border_water's: lists of rings,
    the first the outline, the others holes) in the span x span tiles from
    (til_x_left, til_y_top)."""
    from PIL import ImageDraw
    im = Image.new("L", (size, size), 0)
    draw = ImageDraw.Draw(im)
    for rings in polygons:
        for (k, ring) in enumerate(rings):
            (px, py) = _raster_px(ring, til_x_left, til_y_top, zoomlevel,
                                  size / span)
            if (px.max() < 0 or px.min() > size
                    or py.max() < 0 or py.min() > size):
                if k == 0:
                    break  # none of it here, nor of its holes
                continue
            draw.polygon(list(zip(px.tolist(), py.tolist())),
                         fill=0 if k else 255)
    return numpy.asarray(im, dtype=numpy.float32) / 255


def water_raster(tris, til_x_left, til_y_top, zoomlevel, size, span=16):
    """(size, size) float32, 1 on the inland water triangles (tris: (N, 3, 2)
    lon, lat) in the span x span tiles from (til_x_left, til_y_top) (16: a
    texture), 0 elsewhere; None if there is no water."""
    if tris is None or not len(tris):
        return None
    from PIL import ImageDraw
    (px, py) = _raster_px(tris, til_x_left, til_y_top, zoomlevel,
                          size / span)
    near = ((px.max(1) >= 0) & (px.min(1) <= size)
            & (py.max(1) >= 0) & (py.min(1) <= size))
    if not near.any():
        return None
    im = Image.new("L", (size, size), 0)
    draw = ImageDraw.Draw(im)
    for (xs, ys) in zip(px[near], py[near]):
        draw.polygon(list(zip(xs.tolist(), ys.tolist())), fill=255)
    a = numpy.asarray(im, dtype=numpy.float32) / 255
    return a if a.any() else None


def tile_box(size, lat, lon, til_x_left, til_y_top, zoomlevel, span):
    """(i0, i1, j0, j1): the columns and rows of a (size, size) raster of
    the span x span tiles from (til_x_left, til_y_top) that lie inside the
    1x1 degree tile (lat, lon: its south-west corner); empty ranges when it
    does not reach into it."""
    n = 2.0 ** zoomlevel
    scale = size / span

    def y_of(la):
        la = math.radians(la)
        return ((1 - math.log(math.tan(la) + 1 / math.cos(la)) / math.pi)
                / 2 * n - til_y_top) * scale
    x0 = ((lon / 360 + 0.5) * n - til_x_left) * scale
    x1 = (((lon + 1) / 360 + 0.5) * n - til_x_left) * scale
    return (max(0, math.ceil(x0)), min(size, math.floor(x1)),
            max(0, math.ceil(y_of(lat + 1))), min(size, math.floor(y_of(lat))))


def beyond_tile(a, lat, lon, til_x_left, til_y_top, zoomlevel, span,
                reach=None):
    """a (water_raster's, span tiles from til_x_left, til_y_top) with the
    pixels outside the 1x1 degree tile (lat, lon: its south-west corner)
    given the value of the nearest pixel inside: the tile's mesh knows only
    its own water, and a lake going on into the next tile must not get a
    shore at the tile's border (a band of photo on each side of it).
    reach (pixels): copied only this far, 0 beyond."""
    size = a.shape[0]
    (i0, i1, j0, j1) = tile_box(size, lat, lon, til_x_left, til_y_top,
                                zoomlevel, span)
    if i0 >= i1 or j0 >= j1:
        return a
    r = numpy.arange(size)
    cols = numpy.clip(r, i0, i1 - 1)
    rows = numpy.clip(r, j0, j1 - 1)
    out = a[rows][:, cols]
    if reach is not None:
        far = ((numpy.abs(rows - r) > reach)[:, None]
               | (numpy.abs(cols - r) > reach)[None, :])
        out = numpy.where(far, 0, out).astype(a.dtype)
    return out


def lake_groups(beyond):
    """The passes of a lake step: the lakes over the tile's border and its
    other lakes each on their own when the former are known (border_water),
    else all together."""
    return ("all",) if beyond is None else ("over", "own")


def lake_mask(group, tris, beyond, lat, lon, til_x_left, til_y_top,
              zoomlevel, size, span, reach=None):
    """(size, size) float32 mask of a lake_groups group in the span x span
    tiles from (til_x_left, til_y_top), or None if it has no water there.

    "over": the lakes over the border, from their OSM shapes alone, on both
    sides: the next tile has the same mask in its copy of the texture and
    does the same to them (#284: a lake wide on one side of the border and
    narrow on the other was faded to a dark water in one tile only, a
    straight edge along 46 S at 170.1 E). "own": the tile's other lakes,
    which the next tile does not know: a dark one beside a turquoise border
    lake would tint that on one side only (20 levels at 49.3 S, 73 W).
    "all": the border lakes are not known, the water at the border is
    copied beyond it (beyond_tile, reach)."""
    if group == "over":
        m = polygon_raster(beyond, til_x_left, til_y_top, zoomlevel, size,
                           span)
        return m if m.any() else None
    own = water_raster(tris, til_x_left, til_y_top, zoomlevel, size, span)
    if own is None:
        return None
    if group == "all":
        return beyond_tile(own, lat, lon, til_x_left, til_y_top, zoomlevel,
                           span, reach)
    over = polygon_raster(beyond, til_x_left, til_y_top, zoomlevel, size, span)
    if over.any():
        # the mesh's shore is not quite the polygon's: no slivers of it left
        own = numpy.where(_blur_image(over, 2.0) > 0.02, 0, own)
    return own.astype(numpy.float32) if own.any() else None


BEYOND_M = 300.0  # at a tile's border the water colour is that of the
BLEND_M = 1500.0  # water within this of the border on both sides (the next
# tile's as the border's copy), blended into the tile's own colour over
# BLEND_M: both tiles see nearly the same water there and meet at one
# colour. Copied across a whole lake the border's water took the far
# shore's forest for water; each tile's own colour (its 1 km hold) differs
# from the next one's where the water changes across the border (a silt
# plume on Langvatnet: 6 to 15 levels at 14 E, +66+013/+66+014, 2026-12-12)


def _box(a, r, axis):
    """Mean over 2r+1 cells along axis; edges repeat."""
    pad = [(0, 0)] * a.ndim
    pad[axis] = (r + 1, r)
    c = numpy.cumsum(numpy.pad(a, pad, mode="edge"), axis=axis,
                     dtype=numpy.float64)
    n = a.shape[axis]
    hi = numpy.take(c, numpy.arange(2 * r + 1, 2 * r + 1 + n), axis=axis)
    lo = numpy.take(c, numpy.arange(0, n), axis=axis)
    return ((hi - lo) / (2 * r + 1)).astype(numpy.float32)


def _blur_image(a, sigma_px):
    """a (2D) under a near-Gaussian of sigma_px (three box passes per axis,
    fast at any sigma); edges repeat."""
    r = max(1, int(round((math.sqrt(4 * sigma_px ** 2 + 1) - 1) / 2)))
    for axis in (0, 1):
        for _ in range(3):
            a = _box(a, r, axis)
    return a


def _normalised(a, weight, sigma):
    """(a averaged over weight under a Gaussian of sigma px, the share of
    weight under it): the average means little where the share is ~0."""
    bw = _blur_image(weight, sigma)
    return (numpy.stack([_blur_image(a[..., k] * weight, sigma) / (bw + 1e-6)
                         for k in range(a.shape[-1])], axis=-1), bw)


WATER_ICE = 225  # all channels: ice on the reference's lake (or the mask over
# an ice sheet's edge), no water colour: such lakes were white in brown summer
# land beside Greenland's ice (2026-12-31, #298)
WATER_KNOWN = 0.05  # share of open water under the wide Gaussian from which
# its colour counts; below, the photo stays (a braided river's channels, a
# delta's edge: with no open water near, the average was nearly black and
# printed dark smudges beside the islands, +66+013, 2026-12-12)


def water_colour(ref3, water3, metres_per_px, inside=None):
    """(colour, known) of the middle third of ref3 (an RGB image of the 3x3
    reference pieces around a texture; water3 its inland water mask, at any
    size): the water colour from the reference's water only, away from its
    shore, and how far it is known (0..1, WATER_KNOWN). inside: (i0, i1,
    j0, j1), the tile in ref3's pixels (tile_box), when the water beyond its
    border is only guessed: the colour at its border is then that of the
    water near the border on both sides (BEYOND_M)."""
    n = ref3.size[0]
    ref = numpy.asarray(ref3.convert("RGB"), dtype=numpy.float32)
    m = numpy.asarray(Image.fromarray(water3, "F").resize(
        (n, n), Image.Resampling.BILINEAR))
    m_px = metres_per_px * 3 * 4096 / n  # metres per reference pixel
    core = (_blur_image(m, SHORE_KEEP_M / m_px) > 0.75).astype(numpy.float32)
    if not core.any():
        core = (m > 0.5).astype(numpy.float32)
    core = core * (ref.min(axis=2) < WATER_ICE)
    (fine, bf) = _normalised(ref, core, WATER_SIGMA_M / m_px)
    (wide, bw) = _normalised(ref, core, WATER_WIDE_M / m_px)
    # where even the wide average is unknown, all the water of the 3x3 (the
    # weight is 0 there: only a colour that is never black)
    whole = (ref * core[..., None]).sum(axis=(0, 1)) / max(core.sum(), 1)
    wide = numpy.where((bw > WATER_KNOWN)[..., None], wide, whole)
    fine = numpy.where((bf > WATER_KNOWN)[..., None], fine, wide)
    colour = numpy.clip(fine, wide - WATER_HOLD, wide + WATER_HOLD)
    known = numpy.clip(bw / WATER_KNOWN, 0, 1)
    if inside is not None:
        (i0, i1, j0, j1) = inside
        (r, c) = numpy.ogrid[0:n, 0:n]
        # distance (pixels) to the tile's border, negative outside; where
        # the tile goes on past ref3's edge that edge is no border
        d = numpy.full((n, n), 2.0 * n, numpy.float32)
        for (dist, cut) in ((c - i0, i0 <= 0), (i1 - 1 - c, i1 >= n),
                            (r - j0, j0 <= 0), (j1 - 1 - r, j1 >= n)):
            if not cut:
                d = numpy.minimum(d, dist)
        band = core * (numpy.abs(d) <= BEYOND_M / m_px)
        (near, bn) = _normalised(ref, band, WATER_SIGMA_M / m_px)
        # farther off, where the band is out of the fine average's reach,
        # its wide one; both held as the colour itself is. A cut where the
        # fine one ended drew a line along the border 420 m off it, 25
        # levels on a glacier's lake at 49.09 S, 74 W (#284)
        (far, bf) = _normalised(ref, band, WATER_WIDE_M / m_px)
        s = numpy.clip((bn - WATER_KNOWN) / (0.5 - WATER_KNOWN), 0, 1)
        near = far + (numpy.clip(near, far - WATER_HOLD, far + WATER_HOLD)
                      - far) * s[..., None]
        t = (numpy.clip(1 - d / (BLEND_M / m_px), 0, 1)
             * numpy.clip(bf / WATER_KNOWN, 0, 1))
        colour = colour + (near - colour) * t[..., None]
    third = (slice(n // 3, 2 * n // 3),) * 2
    return (numpy.ascontiguousarray(colour[third]),
            numpy.ascontiguousarray(known[third]))


def lake_fade(image, colour, water, metres_per_px, margin=0, known=None,
              ref=None):
    """image with its inland water (water: a float mask, square, 1 = water,
    with margin pixels of the ground around the texture on each side, so
    that the distance to the shore does not stop at the texture's border)
    faded into colour (water_colour's, any size; known: where it is known,
    the same size) away from the shore; image itself when no pixel is far
    enough from the shore. ref: the reference (RGB image) under the texture:
    ice on water it shows open goes, up to the shore (#306)."""
    work = water.shape[0] - 2 * margin
    m_px = metres_per_px * image.size[0] / work  # metres per work pixel
    # distance from a straight shore d by the blurred mask: b = Phi(d / sig)
    # (Phi the normal CDF); weight 0 within SHORE_KEEP_M, 1 beyond
    # SHORE_KEEP_M + SHORE_FADE_M. A bay or a narrow lake gets less.
    sig = (SHORE_KEEP_M + SHORE_FADE_M) / 2 / m_px
    b = _blur_image(water, sig)
    phi = lambda d: 0.5 * (1 + math.erf(d / m_px / sig / math.sqrt(2)))
    (b0, b1) = (phi(SHORE_KEEP_M), phi(SHORE_KEEP_M + SHORE_FADE_M))
    w = numpy.clip((b - b0) / (b1 - b0), 0, 1) * (water > 0.5)
    w = numpy.ascontiguousarray(w[margin:margin + work, margin:margin + work])
    if known is not None:
        w *= numpy.asarray(Image.fromarray(known.astype(numpy.float32), "F")
                           .resize((work, work), Image.Resampling.BILINEAR))
    if not w.any() and ref is None:
        return image
    colour = numpy.stack([numpy.asarray(Image.fromarray(
        numpy.ascontiguousarray(colour[..., k]), "F").resize(
        (work, work), Image.Resampling.BICUBIC)) for k in range(3)], axis=-1)
    own = to_lab(numpy.asarray(image.convert("RGB").resize(
        (work, work), Image.Resampling.BOX)))
    grey = numpy.hypot(own[..., 1], own[..., 2]) <= LAKE_ICE_C
    own = own[..., 0]
    light = to_lab(colour)[..., 0]
    lighter = own - light
    keep = numpy.clip((lighter - KEEP_L[0]) / (KEEP_L[1] - KEEP_L[0]), 0, 1)
    keep = numpy.clip(_blur_image(keep, KEEP_M / m_px) * 2, 0, 1)
    w *= 1 - keep
    if ref is not None:
        near = _blur_image(water, LAKE_ICE_SHORE_M / m_px)[
            margin:margin + work, margin:margin + work] > 0.1
        open_water = to_lab(numpy.asarray(ref.convert("RGB").resize(
            (work, work), Image.Resampling.BICUBIC)))[..., 0]
        ice = (near & grey & (own >= LAKE_ICE_L) & (light > 0)
               & (open_water <= light + LAKE_ICE_REF))
        if ice.any():
            w = numpy.maximum(w, numpy.clip(2 * _blur_image(
                ice.astype(numpy.float32), 1.0), 0, 1))
    if not w.any():
        return image
    size = image.size[0]
    if work != size:
        w = numpy.asarray(Image.fromarray(w, "F").resize(
            (size, size), Image.Resampling.BICUBIC)).clip(0, 1)
        colour = numpy.stack([numpy.asarray(Image.fromarray(
            numpy.ascontiguousarray(colour[..., k]), "F").resize(
            (size, size), Image.Resampling.BICUBIC)) for k in range(3)],
            axis=-1)
    out = numpy.asarray(image.convert("RGB"), dtype=numpy.float32)
    out += (colour - out) * w[..., None]
    return Image.fromarray(out.clip(0, 255).round().astype(numpy.uint8))
