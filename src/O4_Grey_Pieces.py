"""GO2's grey placeholder pieces over water found (#207).

GO2 answers some pieces with a grey-white grain instead of a photo: no 404,
so #117's fallback never sees them. At Anegada (+18-065, flown 2026-12-15)
a block of 3 x 9 ZL18 pieces on the reef flats (TUPA's airport cover) is
such grain at z18, z17 and partly z16, while z15 and z14 show the reef;
Arc has it clean at z18. With XP12 water the grain shows as white
rectangles on the flats, and sea_depth_fade (#187), rightly refusing it as
water colour, turns its sea part into a navy hole.

A scan of 100 built tiles (2026-12-15, 19,128 GO2 textures) found 6,063
pieces of grey-white grain. The 4,199 on land were all real: glaciers,
snowfields, a ski area, bright scrub; grain and colour alone cannot tell
them from the placeholder. The 1,864 over water or on the shore were the
placeholder (Patagonia's Pacific coast, Java, Majuro, Okinawa, the
Caribbean). So a piece is a placeholder only where the step 3 mesh says
water (CORE_WATER) - or on land too where no snow falls (#191's rule):
Anegada's salt ponds are land in the mesh, white grain at z18 inside
their outline and pink-green at z14 - and its pieces are also compared
with the provider's
own image four levels lower (one piece for the whole texture), where the
placeholder is gone: grey-white there too is sea ice or a glacier front,
which stays.

The grain is told from snow and glint by how its detail falls off when
halved (SCALE_MAX): f2/f1 0.73-0.82 on the placeholder, 0.68 and up on
real snow, about 1.0 on glint (2026-12-15, lab199).

GO2 also answers some sea pieces with a washed-out grey-blue picture
(#211; Anegada's south reef flats at z16, flown 2026-12-16; channels of the
Virgin Islands): too smooth for the grain test, but far paler and greyer
than GO2's own image four levels lower at the same place, where Arc and BI
show the reef. sea_depth_fade then turned it into a navy rectangle against
the turquoise flats beside it. Such a piece on water is taken only from a
fallback piece much closer in colour to that lower image; clouds over the
sea meet the same test and go the same way when a fallback is clear there.

GO2 also answers parts of some pieces with streaky blown-out white
(#214; Anegada at z16, in GO2's own image before any rule: a white bar
across the north reef and a white block in the green salt pond, both
smaller than a piece, so neither the grain test nor #211's piece means
see them). GO2's own image four levels lower shows the reef and the pond
there. The pieces a group of WHITE_MIN cells of 64 px lies in, cells
grey-white where that lower image is neither grey-white nor as bright,
are taken from a fallback piece with real detail that is not grey-white
on those cells (the lower image is another capture: its colour is no
target here), on water and on land, but only where no snow falls (#191):
snow, glaciers and sea ice are white over large areas in one capture and
not in another.

Pure numpy and PIL, no I/O: O4_Imagery_Utils fetches the pieces.
"""

import numpy
from PIL import Image, ImageFilter

LUMA = numpy.array([0.299, 0.587, 0.114], dtype=numpy.float32)
BLOCK = 8  # px: grain is judged on blocks of this side
GREY_SAT = 0.08  # (max - min) / max of a grey pixel
GREY_LUMA = 150.0  # and its brightness
GRAIN_FINE = 8.0  # a block's mean difference to its own half resolution
CORE_SHARE = 0.5  # a piece's share of grey grainy blocks to be a core
JOIN_SHARE = 0.3  # a piece next to a core joins with this much grain or
# grey-white (Anegada's ponds end in smooth white with little grain)
SCALE_MAX = 0.85  # f2/f1 of a core piece
# The placeholder's grain is noise from pixel to pixel; sun glint and waves
# under clouds go on over a few pixels. Largest correlation of the fine
# detail (finer than 4 px) with itself 1-2 px away: 0.34-0.46 on Anegada's
# placeholders and a grey block at +66+013, 0.61-0.69 on the glint beside
# Anegada's clouds (2026-12-15).
CORR_MAX = 0.52
CORE_WATER = 0.5  # share of a core piece that is water by the mesh
REF_WHITE = 0.5  # grey-white share in the level-4 image: real white
ALT_GRAIN_MAX = 0.1  # a fallback piece with more grain is no better
FEATHER_PX = 6  # the pasted fallback fades into the own photo over this
# GO2 blends a placeholder's edge into the photo over 60-80 px (Anegada's
# south column): grain in the photo's colour, which the grey test misses
# and which was left as a pale rim; in Anegada's salt ponds it ends in
# smooth blown-out white. Grainy blocks of any colour and grey-white
# blocks this close to the placeholder go with it.
HALO_PX = 128
# #211: a washed piece is this much brighter than GO2's image four levels
# lower and this much less saturated (Anegada's block: +60 to +80 luma,
# saturation 0.14 against 0.75; the reef flats beside it within 15 and
# 0.05), on water by the mesh
WASH_LUMA = 40.0
WASH_SAT = 0.15
# only pale pieces are worth fetching the lower image for
PALE_SAT = 0.3
PALE_LUMA = 110.0
# a fallback piece stands in for a washed one only this much closer in
# colour to the lower image
WASH_CLOSER = 0.5
# #214: white blocks, judged on cells this many across a texture (64 px
# of a 4096 px texture, 4 x 4 cells a piece); a cell is white with this
# share of grey-white blocks where the lower image has less than
# REF_GREY_MAX of them and is WASH_LUMA darker (Anegada: 0.3-0.9 and +38
# to +61 on the reef strip and in the pond, at most 0.05 and +25 on the
# reef and the sand beside them); a group of WHITE_MIN such cells takes
# the pieces it lies in (the reef strip is one cell tall)
WHITE_CELLS = 64
WHITE_GREY = 0.3
REF_GREY_MAX = 0.2
WHITE_MIN = 4


def _grey(a):
    (mx, mn) = (a.max(axis=2), a.min(axis=2))
    return ((mx - mn) < GREY_SAT * numpy.maximum(mx, 1)) & (a @ LUMA > GREY_LUMA)



def _fine(g):
    (h, w) = g.shape
    half = g.reshape(h // 2, 2, w // 2, 2).mean(axis=(1, 3))
    return (numpy.abs(g - numpy.repeat(numpy.repeat(half, 2, 0), 2, 1)),
            half)


def grainy_blocks(a):
    """bool (H / BLOCK, W / BLOCK): the blocks of a (float RGB, sides a
    multiple of BLOCK) with grain, of any colour."""
    (h, w) = a.shape[:2]
    (f1, _) = _fine(a @ LUMA)
    return f1.reshape(h // BLOCK, BLOCK, w // BLOCK, BLOCK).mean(
        axis=(1, 3)) > GRAIN_FINE


def grey_blocks(a):
    """bool (H / BLOCK, W / BLOCK): the blocks of a (float RGB, sides a
    multiple of BLOCK) that are mostly grey-white."""
    (h, w) = a.shape[:2]
    return _grey(a).reshape(h // BLOCK, BLOCK, w // BLOCK, BLOCK).mean(
        axis=(1, 3)) > 0.5


def grain_blocks(a):
    """bool (H / BLOCK, W / BLOCK): the blocks of a (float RGB, sides a
    multiple of BLOCK) that are mostly grey-white and grainy."""
    return grey_blocks(a) & grainy_blocks(a)


def _grow(m, blocks):
    """bool m dilated by blocks cells (a square)."""
    im = Image.fromarray(m.astype(numpy.uint8) * 255, "L")
    while blocks > 0:
        k = min(2 * blocks + 1, 15)
        im = im.filter(ImageFilter.MaxFilter(k))
        blocks -= k // 2
    return numpy.asarray(im) > 0


def piece_shares(a, pieces=16):
    """(pieces, pieces) share of each piece's blocks that grain_blocks
    finds."""
    g = grain_blocks(a).astype(numpy.float32)
    k = g.shape[0] // pieces
    return g.reshape(pieces, k, pieces, k).mean(axis=(1, 3))


def scale_ratio(g):
    """f2 / f1 of a grey piece g (float, sides a multiple of 4): its detail
    at half resolution over its detail at its own."""
    (a1, h1) = _fine(g)
    (a2, _) = _fine(h1)
    return float(a2.mean() / max(a1.mean(), 1e-3))


def grain_corr(g):
    """Largest correlation of g's (float, sides a multiple of 4) detail
    finer than 4 px with itself shifted by 1 or 2 px, along the axes or
    the diagonals."""
    (h, w) = g.shape
    m = g.reshape(h // 4, 4, w // 4, 4).mean(axis=(1, 3))
    d = g - numpy.repeat(numpy.repeat(m, 4, 0), 4, 1)
    d = d - d.mean()
    v = max(float((d * d).mean()), 1e-6)
    best = -1.0
    for (dy, dx) in ((0, 1), (1, 0), (1, 1), (1, -1), (0, 2), (2, 0),
                     (2, 2), (2, -2)):
        if dx >= 0:
            (a, b) = (d[dy:, dx:], d[:h - dy, :w - dx])
        else:
            (a, b) = (d[dy:, :w + dx], d[:h - dy, -dx:])
        best = max(best, float((a * b).mean()) / v)
    return best


def per_piece(raster, pieces=16):
    """(pieces, pieces) mean of raster (2D, sides a multiple of pieces)."""
    k = raster.shape[0] // pieces
    return raster.reshape(pieces, k, pieces, k).mean(axis=(1, 3))


def components(mask):
    """The 4-connected groups of True cells of mask, each a sorted list of
    (row, col)."""
    seen = numpy.zeros_like(mask, dtype=bool)
    out = []
    (h, w) = mask.shape
    for r0 in range(h):
        for c0 in range(w):
            if not mask[r0, c0] or seen[r0, c0]:
                continue
            todo = [(r0, c0)]
            seen[r0, c0] = True
            comp = []
            while todo:
                (r, c) = todo.pop()
                comp.append((r, c))
                for (rr, cc) in ((r - 1, c), (r + 1, c), (r, c - 1),
                                 (r, c + 1)):
                    if 0 <= rr < h and 0 <= cc < w and mask[rr, cc] \
                            and not seen[rr, cc]:
                        seen[rr, cc] = True
                        todo.append((rr, cc))
            out.append(sorted(comp))
    return out


def placeholder_pieces(a, water, ref, pieces=16, shares=None,
                       land_too=False):
    """(pieces, pieces) bool: the pieces of a (float RGB texture) that are
    GO2's grey placeholder. water: float raster (any size a multiple of
    pieces), 1 on water by the mesh. ref: float RGB of the same area four
    levels lower (any size a multiple of pieces), None if not had (then
    nothing is taken: snow and ice could not be told apart). A core piece
    is grainy, has the placeholder's fall-off and pixel noise (not glint)
    and lies on water (anywhere
    with land_too); pieces with JOIN_SHARE grain or grey-white touching a
    core join it;
    none of them may be grey-white at the lower level, where salt pans,
    dunes, glaciers and sea ice are white too."""
    if ref is None or water is None:
        return numpy.zeros((pieces, pieces), dtype=bool)
    if shares is None:
        shares = piece_shares(a, pieces)
    white = per_piece(_grey(ref).astype(numpy.float32), pieces) >= REF_WHITE
    wet = per_piece(water.astype(numpy.float32), pieces) >= CORE_WATER
    if land_too:
        wet[:] = True
    k = a.shape[0] // pieces
    lum = a @ LUMA
    core = numpy.zeros((pieces, pieces), dtype=bool)
    for (r, c) in zip(*numpy.where((shares > CORE_SHARE) & wet & ~white)):
        g = lum[r * k:(r + 1) * k, c * k:(c + 1) * k]
        core[r, c] = scale_ratio(g) < SCALE_MAX and grain_corr(g) < CORR_MAX
    if not core.any():
        return core
    take = numpy.zeros_like(core)
    pale = per_piece(grey_blocks(a).astype(numpy.float32), pieces)
    for comp in components(((shares > JOIN_SHARE) | (pale > JOIN_SHARE))
                           & ~white):
        if any(core[q] for q in comp):
            for q in comp:
                take[q] = True
    return take


def _sat(v):
    (mx, mn) = (v.max(axis=-1), v.min(axis=-1))
    return (mx - mn) / numpy.maximum(mx, 1)


def cell_means(a, cells):
    """(cells, cells, 3) mean colour of a (float RGB, sides a multiple of
    cells)."""
    k = a.shape[0] // cells
    return a.reshape(cells, k, cells, k, 3).mean(axis=(1, 3))


def washed_cells(a, ref, cells):
    """bool (cells, cells): the cells of a far paler and greyer than the
    same cells of ref (float RGB of the same area, any size a multiple of
    cells)."""
    (pa, pr) = (cell_means(a, cells), cell_means(ref, cells))
    return ((pa @ LUMA - pr @ LUMA > WASH_LUMA)
            & (_sat(pr) - _sat(pa) > WASH_SAT))


def pale_pieces(a, water, pieces=16):
    """bool (pieces, pieces): the pieces on water pale enough to be washed
    out; nothing without the mesh."""
    if water is None:
        return numpy.zeros((pieces, pieces), dtype=bool)
    pa = cell_means(a, pieces)
    return ((per_piece(water.astype(numpy.float32), pieces) >= CORE_WATER)
            & (_sat(pa) < PALE_SAT) & (pa @ LUMA > PALE_LUMA))


def washed_pieces(a, water, ref, pieces=16):
    """bool (pieces, pieces): the pieces of a (float RGB texture) on water
    that are washed out against ref (its area four levels lower; None: not
    had, nothing taken) (#211)."""
    if ref is None:
        return numpy.zeros((pieces, pieces), dtype=bool)
    return pale_pieces(a, water, pieces) & washed_cells(a, ref, pieces)


def white_cells(a, ref, cells=WHITE_CELLS):
    """bool (cells, cells): the cells of a (float RGB texture) that are
    grey-white where ref (its area four levels lower, any size a multiple
    of cells) is neither grey-white nor as bright (#214)."""
    own = per_piece(grey_blocks(a).astype(numpy.float32), cells)
    low = per_piece(_grey(ref).astype(numpy.float32), cells)
    (pa, pr) = (cell_means(a, cells), cell_means(ref, cells))
    return ((own > WHITE_GREY) & (low < REF_GREY_MAX)
            & (pa @ LUMA - pr @ LUMA > WASH_LUMA))


def white_pieces(a, ref, pieces=16, cells=WHITE_CELLS):
    """bool (pieces, pieces): the pieces of a that a group of WHITE_MIN
    white_cells (4-connected) lies in (ref None: not had, nothing taken)
    (#214)."""
    out = numpy.zeros((pieces, pieces), dtype=bool)
    if ref is None:
        return out
    k = cells // pieces
    for comp in components(white_cells(a, ref, cells)):
        if len(comp) >= WHITE_MIN:
            for (r, c) in comp:
                out[r // k, c // k] = True
    return out


def white_gone(im, cells):
    """True when im (float RGB of one piece) is not grey-white on the
    cells (bool, its white_cells, any side dividing its blocks) where the
    own piece is (#214): the fallback shows something there."""
    if not cells.any():
        return False
    share = per_piece(grey_blocks(im).astype(numpy.float32), cells.shape[0])
    return bool(share[cells].mean() < REF_GREY_MAX)


def maybe_white(a, pieces=16):
    """True when some piece of a has enough grey-white blocks for
    white_pieces to find it: only then is the lower image worth
    fetching."""
    # a group of WHITE_MIN cells has at least a quarter of them in one piece
    share = WHITE_MIN / 4 / (WHITE_CELLS // pieces) ** 2 * WHITE_GREY
    return bool((per_piece(grey_blocks(a).astype(numpy.float32), pieces)
                 >= share).any())


def closer_to(im, ref_rgb, own_rgb):
    """im's (float RGB) mean colour is WASH_CLOSER closer to ref_rgb than
    own_rgb is."""
    m = im.reshape(-1, 3).mean(axis=0)
    return bool(numpy.linalg.norm(m - ref_rgb)
                <= WASH_CLOSER * numpy.linalg.norm(own_rgb - ref_rgb))


def paste_mask(own, in_block, have, washed=None):
    """float (H, W) in 0..1 over a region of whole pieces (own: its float
    RGB; in_block, have: bool per piece, a placeholder piece; the fallback
    has that piece): 1 on the placeholder pieces, on the grey grain the
    placeholder leaves in the pieces beside them (its border is not always
    on the piece grid) and on its blended edge (HALO_PX), one block wider
    and then feathered by FEATHER_PX, 0 where the fallback has no
    piece. washed: bool per BLOCK of the region, the washed-out picture
    (#211), which goes beside the pieces as the grain does: its border is
    on a finer grid than the pieces' (Anegada: 0.2 piece into the next
    one, a pale rim left)."""
    (h, w) = in_block.shape
    (H, W) = own.shape[:2]
    (sy, sx) = (H // h, W // w)

    def up(m, ky, kx):
        return numpy.repeat(numpy.repeat(m, ky, 0), kx, 1)

    grain = grain_blocks(own)
    near = up(in_block, sy // BLOCK, sx // BLOCK)
    # the pieces beside a placeholder piece: its grain there goes too
    beside = numpy.zeros_like(in_block)
    for (r, c) in zip(*numpy.where(in_block)):
        beside[max(r - 1, 0):r + 2, max(c - 1, 0):c + 2] = True
    beside = up(beside & have, sy // BLOCK, sx // BLOCK)
    if washed is not None:
        grain = grain | washed
    base = near | (grain & beside)
    halo = (grainy_blocks(own) | grey_blocks(own)) & \
        _grow(base, HALO_PX // BLOCK)
    # a block alone is noise; the edge's grain is a band
    halo = numpy.asarray(Image.fromarray(halo.astype(numpy.uint8) * 255,
                                         "L").filter(ImageFilter.BoxBlur(1)),
                         dtype=numpy.float32) > 85
    m = _grow(base | halo, 1) & up(have, sy // BLOCK, sx // BLOCK)
    m = Image.fromarray(up(m.astype(numpy.uint8) * 255, BLOCK, BLOCK), "L")
    m = m.filter(ImageFilter.GaussianBlur(FEATHER_PX))
    out = numpy.asarray(m, dtype=numpy.float32) / 255
    return out * up(have, sy, sx)
