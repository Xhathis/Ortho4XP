"""Capture seams levelled out on inland water (#183).

GO2 mosaics captures of different days. On land their borders hide in the
ground's own detail, on a lake they show as straight edges between two
water colours: a block 30 levels darker with straight sides and a 20 m dark
line beside it on the lake at 14.01 E, 66.40 N (+66+013/+66+014, flown
2026-12-13). X-Plane draws the photo over its own water there (the
_water_overlay terrains), so the whole block is seen.

A seam is a straight line (any angle) along which the photo steps from one
colour to another for at least SEAM_MIN_M, with water on both sides. The
water is cut along the seams into pieces; the largest piece of each lake
keeps its colour and every other piece is shifted, smoothly along its seams,
to the colour of the piece beyond. The photo's own detail (waves, sediment,
shallows) stays: only the step between the captures goes.

Pure numpy and PIL, no I/O: O4_Imagery_Utils gives the texture and its
water mask.
"""

import math

import numpy
from PIL import Image, ImageDraw

WORK_PX = 2048  # the texture is searched at this size (~2 m at ZL16, 66 N)
SEAM_MIN_M = 250.0  # a seam is straight (within a pixel) for at least
# this long; a plume's or a wind slick's edge bends away within it (one of
# 500 m radius stays within 3 px of its tangent for 200 m)
AXIS_DEG = 1  # a seam is this close (degrees) to a texture axis
ICE_MIN = 150.0  # water as bright as this in each of R, G, B is ice or
SLUSH_MIN = 110.0  # snow, and from this when grey (saturation < 0.2): slush
# on a thawing lake (+66+014, survey 2026-12-13); glacial milk is as light
# but turquoise
STRAIGHT_PX = 2.0  # the edge keeps within this of a straight line
SEAM_STEP = 8.0  # and steps at least this much (mean of R, G, B), on
# average over SEAM_AVG_M along it (GO2's blocks on Langvatnet: 25-50)
SEAM_AVG_M = 75.0
RAMP_M = 16.0  # GO2 blends its seams over up to ~25 m: the colour on each
FLANK_M = 20.0  # side is taken from RAMP_M to RAMP_M + FLANK_M off the line
EDGE_GRAD = 2.0  # gradient (levels per work pixel) of a pixel that votes
MAX_LINES = 40  # strongest candidate lines tested per texture
EXTEND_M = 150.0  # a seam ends inside water short of the shore (detection
# needs water on both flanks) or of the seam it meets: it is drawn on to
# whichever comes first within this length
SAMPLE_M = 15.0  # spacing of the colour differences along a seam
BORDER_FADE_M = 1000.0  # see _border_fade
LINE_M = 48.0  # a line left beside a seam is looked for this far off it
DECAY_M = 1500.0  # a piece's correction is half its seam's at this distance
# from it: a capture block of a km or two moves whole, a lake's far end
# (a delta 2 km beyond a seam) hardly


def _smooth(a, r):
    """Box mean of 2r+1 pixels along both axes, edges repeat."""
    for axis in (0, 1):
        pad = [(0, 0), (0, 0)]
        pad[axis] = (r + 1, r)
        c = numpy.cumsum(numpy.pad(a, pad, mode="edge"), axis=axis,
                         dtype=numpy.float64)
        n = a.shape[axis]
        a = ((numpy.take(c, numpy.arange(2 * r + 1, 2 * r + 1 + n),
                         axis=axis) - numpy.take(c, numpy.arange(n),
                                                 axis=axis))
             / (2 * r + 1)).astype(numpy.float32)
    return a


def _hough_lines(lum, core, n_lines):
    """(theta, rho) of the n_lines strongest straight edges of lum inside
    core: rho = x cos(theta) + y sin(theta), theta the edge's normal."""
    s = _smooth(lum, 2)
    gx = numpy.zeros_like(s)
    gy = numpy.zeros_like(s)
    gx[:, 1:-1] = (s[:, 2:] - s[:, :-2]) / 2
    gy[1:-1, :] = (s[2:, :] - s[:-2, :]) / 2
    mag = numpy.hypot(gx, gy)
    (ys, xs) = numpy.nonzero((mag > EDGE_GRAD) & core)
    if not len(ys):
        return []
    w = numpy.minimum(mag[ys, xs], 4 * EDGE_GRAD)
    deg = numpy.round(numpy.degrees(numpy.arctan2(gy[ys, xs], gx[ys, xs])))
    deg = deg.astype(numpy.int64) % 180
    size = lum.shape[0]
    rmax = int(math.ceil(size * math.sqrt(2)))
    nr = 2 * rmax + 1
    acc = numpy.zeros(180 * nr, dtype=numpy.float64)
    # each pixel votes only for the directions near its own gradient's
    for dd in (-2, -1, 0, 1, 2):
        th = (deg + dd) % 180
        rad = numpy.radians(th)
        rho = numpy.round(xs * numpy.cos(rad) + ys * numpy.sin(rad))
        idx = th * nr + rho.astype(numpy.int64) + rmax
        acc += numpy.bincount(idx, weights=w, minlength=180 * nr)
    acc = acc.reshape(180, nr)
    # GO2's seams follow the texture's grid (survey of 989 lake textures in
    # 7 tiles, 2026-12-13: 154 edges within 0.5 deg of an axis where 9
    # were expected); mountain shadows, ice edges and plumes lie at any
    # angle and were most of the rest
    th = numpy.arange(180)
    off_axis = numpy.minimum(th % 90, 90 - th % 90) > AXIS_DEG
    acc[off_axis] = 0
    lines = []
    for _ in range(n_lines):
        k = int(acc.argmax())
        if acc.flat[k] <= 0:
            break
        (th, r) = divmod(k, nr)
        lines.append((math.radians(th), float(r - rmax)))
        # a seam's neighbours in theta and rho are the same seam
        for dt in range(-3, 4):
            acc[(th + dt) % 180, max(0, r - 3):r + 4] = 0
    return lines


def _runs(ok, gap):
    """[(i0, i1)] of the runs of True in ok (1D), gaps up to gap closed."""
    idx = numpy.nonzero(ok)[0]
    if not len(idx):
        return []
    br = numpy.nonzero(numpy.diff(idx) > gap + 1)[0]
    return [(int(r[0]), int(r[-1])) for r in numpy.split(idx, br + 1)]


def _walk(lum, core, theta, rho, m_px, claimed, step=SEAM_STEP,
          min_m=SEAM_MIN_M):
    """Seams [(x0, y0, x1, y1, step)] along the line (theta, rho): where the
    colour off the line on its normal side minus that on the other side is
    at least step on average over SEAM_AVG_M, for min_m. claimed
    (bool): pixels of seams found before, not found again (a soft, slightly
    bent seam gives many lines in the Hough votes)."""
    size = lum.shape[0]
    (nx, ny) = (math.cos(theta), math.sin(theta))
    (dx, dy) = (-ny, nx)
    t = numpy.arange(-size * 1.5, size * 1.5)
    (px, py) = (rho * nx + t * dx, rho * ny + t * dy)
    inside = (px >= 0) & (px < size) & (py >= 0) & (py < size)
    if inside.sum() < min_m / m_px:
        return []
    (t, px, py) = (t[inside], px[inside], py[inside])
    g = max(1, int(round(RAMP_M / m_px)))
    k = max(2, int(round(FLANK_M / m_px)))
    offs = numpy.arange(g, g + k)
    h = max(3, int(round(SEAM_AVG_M / m_px)))
    # the line may sit a few pixels off the edge (Hough bins): the step
    # is measured at each offset o, and a seam is a run at one offset (a
    # curved edge, a plume's, leaves any one offset as it bends)
    prof = []
    for o in range(-3, 4):
        sx = px[:, None] + (o + offs[None, :]) * nx
        sy = py[:, None] + (o + offs[None, :]) * ny
        qx = px[:, None] + (o - offs[None, :]) * nx
        qy = py[:, None] + (o - offs[None, :]) * ny
        xi = numpy.concatenate([sx, qx], 1).round().astype(numpy.int64)
        yi = numpy.concatenate([sy, qy], 1).round().astype(numpy.int64)
        valid = ((xi >= 0) & (xi < size) & (yi >= 0) & (yi < size)).all(1)
        xi = xi.clip(0, size - 1)
        yi = yi.clip(0, size - 1)
        valid &= core[yi, xi].all(1)
        (cx, cy) = ((px + o * nx).round().astype(numpy.int64).clip(0, size - 1),
                    (py + o * ny).round().astype(numpy.int64).clip(0, size - 1))
        valid &= ~claimed[cy, cx]
        v = lum[yi, xi]
        d = numpy.where(valid, v[:, :k].mean(1) - v[:, k:].mean(1), 0)
        c = numpy.convolve(d, numpy.ones(h), "same")
        n = numpy.convolve(valid.astype(numpy.float64), numpy.ones(h), "same")
        prof.append(numpy.where(n > 0.8 * h, c / numpy.maximum(n, 1), 0))
    prof = numpy.array(prof)  # (7, T)
    seams = []
    for sign in (1, -1):
        sp = sign * prof
        for (i0, i1) in _runs(sp.max(0) >= step, gap=int(h // 4)):
            if (i1 - i0) * m_px < min_m:
                continue
            o = int(sp[:, i0:i1 + 1].mean(1).argmax())
            for (j0, j1) in _runs(sp[o, i0:i1 + 1] >= step,
                                  gap=int(h // 4)):
                if (j1 - j0) * m_px < min_m:
                    continue
                (a0, a1) = (i0 + j0, i0 + j1)
                straight = _straight(lum, px, py, nx, ny, a0, a1, o - 3, g,
                                     m_px, min_m)
                if straight is None:
                    continue
                (a0, a1, u0, u1) = straight
                seams.append((px[a0] + u0 * nx, py[a0] + u0 * ny,
                              px[a1] + u1 * nx, py[a1] + u1 * ny,
                              float(sign * numpy.median(sp[o, a0:a1 + 1]))))
    return seams


def _straight(lum, px, py, nx, ny, a0, a1, o, g, m_px, min_m=SEAM_MIN_M):
    """(a0, a1, u0, u1): the longest part of the run a0..a1 along the line
    where the edge itself (the centre of the photo's change across the
    line, within g of the offset o) keeps to a straight line within
    STRAIGHT_PX, and that line's offsets at its ends; None if shorter than
    min_m. The step test alone takes any edge within g of the line:
    a curved one (a plume's) passes for a few 100 m."""
    size = lum.shape[0]
    u = numpy.arange(-g, g + 1) + o
    t = numpy.arange(a0, a1 + 1)
    xi = (px[t][:, None] + u[None, :] * nx).round().astype(numpy.int64)
    yi = (py[t][:, None] + u[None, :] * ny).round().astype(numpy.int64)
    prof = lum[yi.clip(0, size - 1), xi.clip(0, size - 1)]
    # along the line over a few pixels: noise and waves
    r = 4
    c = numpy.cumsum(numpy.pad(prof, ((r + 1, r), (0, 0)), mode="edge"), 0)
    prof = (c[2 * r + 1:] - c[:-2 * r - 1]) / (2 * r + 1)
    grad = numpy.abs(numpy.diff(prof, axis=1))
    centre = (grad * (u[:-1] + u[1:])[None, :] / 2).sum(1) \
        / numpy.maximum(grad.sum(1), 1e-6)
    keep = numpy.ones(len(t), dtype=bool)
    for _ in range(3):
        if keep.sum() < 2:
            return None
        fit = numpy.polyfit(t[keep], centre[keep], 1)
        resid = numpy.abs(centre - numpy.polyval(fit, t))
        runs = _runs(resid <= STRAIGHT_PX, gap=2)
        if not runs:
            return None
        (j0, j1) = max(runs, key=lambda q: q[1] - q[0])
        keep = numpy.zeros(len(t), dtype=bool)
        keep[j0:j1 + 1] = True
    if (j1 - j0) * m_px < min_m:
        return None
    (b0, b1) = (int(t[j0]), int(t[j1]))
    return (b0, b1, float(numpy.polyval(fit, b0)),
            float(numpy.polyval(fit, b1)))


def find_seams(lum, water, m_px, step=SEAM_STEP, min_m=SEAM_MIN_M,
               n_lines=MAX_LINES):
    """[(x0, y0, x1, y1, step)] in lum's pixels: the capture seams inside
    water (bool, lum's size). m_px: metres per pixel. step, min_m,
    n_lines: the least step, the least length and the candidate lines
    tested (the sea's seams are searched further, #192)."""
    # both flanks must be water: a shore is no seam
    reach = int(math.ceil((RAMP_M + FLANK_M) / m_px)) + 1
    core = _smooth(water.astype(numpy.float32), reach) > 0.999
    size = lum.shape[0]
    claim_im = Image.new("L", (size, size), 0)
    draw = ImageDraw.Draw(claim_im)
    claimed = numpy.zeros((size, size), dtype=bool)
    # parallel seams closer than both flanks are one seam (a soft edge seen
    # twice); kept apart, the sliver between them became a piece of its own
    # with a step of its own (rectangles along the block's edge). A thin
    # line beside an edge is _flatten's.
    width = 2 * int(round((RAMP_M + FLANK_M) / m_px)) + 1
    seams = []
    for (theta, rho) in _hough_lines(lum, core, n_lines):
        found = _walk(lum, water, theta, rho, m_px, claimed, step, min_m)
        for seam in found:
            draw.line(seam[:4], fill=255, width=width)
        if found:
            claimed = numpy.asarray(claim_im) > 0
            seams.extend(found)
    return seams


def _label(mask):
    """(labels, count): the 4-connected pieces of mask (2D bool), 1..count,
    0 outside; from its runs, row by row (no scipy)."""
    (h, w) = mask.shape
    p = numpy.zeros((h, w + 2), dtype=numpy.int8)
    p[:, 1:-1] = mask
    d = numpy.diff(p, axis=1)
    (sy, sx) = numpy.nonzero(d == 1)
    (ey, ex) = numpy.nonzero(d == -1)
    # both come out row by row, left to right: starts and ends pair up
    parent = list(range(len(sy)))

    def root(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i
    first = numpy.searchsorted(sy, numpy.arange(h + 1))
    for y in range(1, h):
        (a0, a1) = (first[y - 1], first[y])
        (b0, b1) = (first[y], first[y + 1])
        if a0 == a1 or b0 == b1:
            continue
        ae = ex[a0:a1]
        a_s = sx[a0:a1]
        for b in range(b0, b1):
            # runs of the row above that overlap run b
            lo = a0 + int(numpy.searchsorted(ae, sx[b], "right"))
            hi = a0 + int(numpy.searchsorted(a_s, ex[b], "left"))
            for a in range(lo, hi):
                (ra, rb) = (root(a), root(b))
                if ra != rb:
                    parent[max(ra, rb)] = min(ra, rb)
    labels = numpy.zeros((h, w), dtype=numpy.int32)
    ids = {}
    for i in range(len(sy)):
        r = root(i)
        if r not in ids:
            ids[r] = len(ids) + 1
        labels[sy[i], sx[i]:ex[i]] = ids[r]
    return (labels, len(ids))


def _extend(seam, water, cut, m_px):
    """seam drawn on at both ends while in water and short of the cuts
    already drawn, up to EXTEND_M: (x0, y0, x1, y1)."""
    (x0, y0, x1, y1) = seam[:4]
    length = math.hypot(x1 - x0, y1 - y0)
    if length == 0:
        return (x0, y0, x1, y1)
    (ux, uy) = ((x1 - x0) / length, (y1 - y0) / length)
    size = water.shape[0]
    ends = []
    for (x, y, sx, sy) in ((x0, y0, -ux, -uy), (x1, y1, ux, uy)):
        for i in range(1, int(EXTEND_M / m_px) + 1):
            (xi, yi) = (int(round(x + sx * i)), int(round(y + sy * i)))
            if not (0 <= xi < size and 0 <= yi < size) \
                    or not water[yi, xi] or cut[yi, xi]:
                break
        ends.append((x + sx * i, y + sy * i))
    return (ends[0][0], ends[0][1], ends[1][0], ends[1][1])


def _shepard(points, values, gx, gy, eps, zero):
    """values (n, 3) at points (n, 2) interpolated to the grid gx, gy by
    inverse cubed distance (eps: its softening, in pixels), drawn towards 0
    by the weight zero (a value 0 far away)."""
    out = numpy.zeros(gx.shape + (3,), dtype=numpy.float64)
    wsum = numpy.full(gx.shape, zero, dtype=numpy.float64)
    for i in range(0, len(points), 64):
        (px, py) = (points[i:i + 64, 0], points[i:i + 64, 1])
        d2 = ((gx[..., None] - px) ** 2 + (gy[..., None] - py) ** 2
              + eps ** 2)
        w = d2 ** -1.5
        out += (w[..., None] * values[i:i + 64]).sum(-2)
        wsum += w.sum(-1)
    return (out / wsum[..., None]).astype(numpy.float32)


def _cut(seams, water, m_px):
    """(lines, cut): the seams drawn on to the shore or to a stronger seam
    (_extend), and the bool raster of their pixels."""
    size = water.shape[0]
    cut_im = Image.new("L", (size, size), 0)
    draw = ImageDraw.Draw(cut_im)
    cut = numpy.zeros((size, size), dtype=bool)
    lines = []
    # strongest first: a weaker seam ends where it meets a stronger one
    for seam in sorted(seams, key=lambda s: -abs(s[4])):
        line = _extend(seam, water, cut, m_px)
        draw.line(line, fill=255, width=3)
        cut = numpy.asarray(cut_im) > 0
        lines.append(line)
    return (lines, cut)


def corrections(rgb, water, seams, m_px, inside=None):
    """(size, size, 3) float32: what to add to rgb (the work image) so that
    the pieces of water between seams meet at one colour; None when no seam
    separates two pieces. inside: (i0, i1, j0, j1), the part of the texture
    in the tile being built (the rest is the next tile's, which converts its
    own copy of the texture from its own water)."""
    size = water.shape[0]
    (lines, cut) = _cut(seams, water, m_px)
    (labels, count) = _label(water & ~cut)
    if count < 2:
        return None
    area = numpy.bincount(labels.ravel(), minlength=count + 1)
    g = int(round(RAMP_M / m_px)) + 2
    k = max(2, int(round(FLANK_M / m_px)))
    off = g + k / 2
    col = numpy.stack([_smooth(numpy.ascontiguousarray(rgb[..., c]),
                               max(1, k // 2)) for c in range(3)], -1)
    step = max(1, int(round(SAMPLE_M / m_px)))
    # each seam's step shared by its two pieces, the smaller one moving the
    # more (a capture block in a lake moves, the lake hardly): {piece:
    # ([points], [values])}
    share = {}
    separating = []
    for (x0, y0, x1, y1) in lines:
        length = math.hypot(x1 - x0, y1 - y0)
        if length < 1:
            continue
        (ux, uy) = ((x1 - x0) / length, (y1 - y0) / length)
        (nx, ny) = (-uy, ux)
        t = numpy.arange(0, length, step)
        (x, y) = (x0 + ux * t, y0 + uy * t)
        ax = (x + nx * off).round().astype(numpy.int64)
        ay = (y + ny * off).round().astype(numpy.int64)
        bx = (x - nx * off).round().astype(numpy.int64)
        by = (y - ny * off).round().astype(numpy.int64)
        ok = ((ax >= 0) & (ax < size) & (ay >= 0) & (ay < size)
              & (bx >= 0) & (bx < size) & (by >= 0) & (by < size))
        (x, y, ax, ay, bx, by) = (v[ok] for v in (x, y, ax, ay, bx, by))
        (la, lb) = (labels[ay, ax], labels[by, bx])
        ok = (la > 0) & (lb > 0) & (la != lb)
        if ok.sum() < 0.5 * len(ok):
            continue
        separating.append((x0, y0, x1, y1))
        (x, y, ax, ay, bx, by, la, lb) = (v[ok] for v in
                                          (x, y, ax, ay, bx, by, la, lb))
        # along a seam the colours beside it change (sediment on one side,
        # clear water on the other): the step is smoothed over a few
        # samples so that the photo's own detail does not print
        d = _running_median(col[by, bx] - col[ay, ax], 5)
        (wa, wb) = (area[la].astype(numpy.float32),
                    area[lb].astype(numpy.float32))
        fa = (wb / (wa + wb))[:, None]
        for (pc, v) in ((la, d * fa), (lb, -d * (1 - fa))):
            for p in numpy.unique(pc):
                sel = pc == p
                e = share.setdefault(int(p), ([], []))
                e[0].append(numpy.stack([x[sel], y[sel]], -1))
                e[1].append(v[sel])
    if not share:
        return None
    coarse = 256
    (gy, gx) = numpy.mgrid[0:coarse, 0:coarse].astype(numpy.float32) \
        * (size / coarse) + size / coarse / 2
    # a line of samples step apart weighs ~2 / (step D^2) at a distance D:
    # the zero weight halves the correction at DECAY_M (2 x DECAY_M: a fifth)
    zero = 2 / (step * (DECAY_M / m_px) ** 2)
    out = numpy.zeros((size, size, 3), dtype=numpy.float32)
    for (p, (pts, vals)) in share.items():
        f = _shepard(numpy.concatenate(pts), numpy.concatenate(vals), gx, gy,
                     eps=off, zero=zero)
        up = numpy.stack([numpy.asarray(Image.fromarray(
            numpy.ascontiguousarray(f[..., c]), "F").resize(
            (size, size), Image.Resampling.BILINEAR)) for c in range(3)], -1)
        sel = labels == p
        out[sel] = up[sel]
    if inside is not None:
        _border_fade(out, labels, inside, m_px)
    lum = _smooth(rgb.mean(-1), 1)
    for line in lines:
        _ramp(out, lum, line, g, off)
    out *= water[..., None]
    # only seams between two pieces: a line inside one piece (a natural
    # edge the search took, its cut not reaching the shore) is left as it is
    for line in separating:
        _flatten(rgb, out, water, line, m_px)
    return out


def _flatten(rgb, out, water, line, m_px):
    """What is left across a seam once its pieces are levelled (GO2's dark
    or light line beside a block's edge, a blend the ramp missed) taken
    out: the profile across the line, averaged along it over SEAM_AVG_M,
    minus the straight line between its ends (LINE_M off the seam)."""
    size = out.shape[0]
    (x0, y0, x1, y1) = line
    length = math.hypot(x1 - x0, y1 - y0)
    w = int(round(LINE_M / m_px))
    h = max(3, int(round(SEAM_AVG_M / m_px)))
    if length < h:
        return
    (ux, uy) = ((x1 - x0) / length, (y1 - y0) / length)
    (nx, ny) = (-uy, ux)
    t = numpy.arange(0, length)
    u = numpy.arange(-w, w + 1)
    xi = (x0 + ux * t[:, None] + nx * u[None, :]).round().astype(numpy.int64)
    yi = (y0 + uy * t[:, None] + ny * u[None, :]).round().astype(numpy.int64)
    inside = ((xi >= 0) & (xi < size) & (yi >= 0) & (yi < size)).all(1)
    (xi, yi) = (xi.clip(0, size - 1), yi.clip(0, size - 1))
    valid = inside & water[yi, xi].all(1)
    if not valid.any():
        return
    v = rgb[yi, xi] + out[yi, xi]  # (T, 2w+1, 3)
    (a, b) = (v[:, :4].mean(1), v[:, -4:].mean(1))
    f = ((u + w) / (2 * w))[None, :, None]
    r = (v - (a[:, None] + (b - a)[:, None] * f)) * valid[:, None, None]
    k = numpy.ones(h)
    n = numpy.convolve(valid.astype(numpy.float64), k, "same")
    rs = numpy.apply_along_axis(lambda c: numpy.convolve(c, k, "same"), 0, r)
    rs = rs / numpy.maximum(n, 1)[:, None, None]
    ok = valid & (n > 0.5 * h)
    # every pixel of the band, by its own (t, u): samples written one by
    # one leave a slanted line's pixels as a ladder of hits and gaps
    pad = w + 1
    (i0, i1) = (max(0, int(min(x0, x1)) - pad),
                min(size, int(max(x0, x1)) + pad + 1))
    (j0, j1) = (max(0, int(min(y0, y1)) - pad),
                min(size, int(max(y0, y1)) + pad + 1))
    (Y, X) = numpy.mgrid[j0:j1, i0:i1]
    tt = numpy.round((X - x0) * ux + (Y - y0) * uy).astype(numpy.int64)
    uu = numpy.round((X - x0) * nx + (Y - y0) * ny).astype(numpy.int64)
    band = (numpy.abs(uu) <= w) & (tt >= 0) & (tt < len(t))
    band[band] &= ok[tt[band]]
    band &= water[j0:j1, i0:i1]
    if band.any():
        sub = out[j0:j1, i0:i1]
        sub[band] -= rs[tt[band], uu[band] + w]


def _border_fade(out, labels, inside, m_px):
    """The corrections of the pieces that go on into the next tile faded
    to 0 at the tile's border, over BORDER_FADE_M: the next tile's copy of
    the texture knows other water beyond the border (its own), so its
    pieces and their corrections differ; at 0 both copies meet. A piece
    within the tile (a capture block in the lake) keeps its correction."""
    size = out.shape[0]
    (i0, i1, j0, j1) = inside
    (r, c) = numpy.ogrid[0:size, 0:size]
    d = numpy.minimum(numpy.minimum(c - i0, i1 - 1 - c),
                      numpy.minimum(r - j0, j1 - 1 - r)).astype(numpy.float32)
    crossing = numpy.unique(labels[(d <= 0) & (labels > 0)])
    if not len(crossing):
        return
    fade = numpy.clip(d / (BORDER_FADE_M / m_px), 0, 1)
    sel = numpy.isin(labels, crossing)
    out[sel] *= fade[sel][:, None]


def _ramp(out, lum, line, half, off):
    """out (the corrections) across a seam's ramp (half pixels each side of
    the line) blended from the one side's to the other's as the photo goes
    from the one side's brightness to the other's: the step goes wherever
    GO2's blend puts it."""
    size = out.shape[0]
    (x0, y0, x1, y1) = line
    length = math.hypot(x1 - x0, y1 - y0)
    if length < 1:
        return
    (ux, uy) = ((x1 - x0) / length, (y1 - y0) / length)
    (nx, ny) = (-uy, ux)
    pad = half + 1
    (i0, i1) = (max(0, int(min(x0, x1)) - pad), min(size, int(max(x0, x1)) + pad + 1))
    (j0, j1) = (max(0, int(min(y0, y1)) - pad), min(size, int(max(y0, y1)) + pad + 1))
    if i0 >= i1 or j0 >= j1:
        return
    (Y, X) = numpy.mgrid[j0:j1, i0:i1].astype(numpy.float32)
    u = (X - x0) * nx + (Y - y0) * ny
    v = (X - x0) * ux + (Y - y0) * uy
    band = (numpy.abs(u) <= half) & (v >= 0) & (v <= length)
    if not band.any():
        return
    (X, Y, u) = (X[band], Y[band], u[band])
    (cx, cy) = (X - u * nx, Y - u * ny)
    qa = ((cx + off * nx).round().astype(numpy.int64).clip(0, size - 1),
          (cy + off * ny).round().astype(numpy.int64).clip(0, size - 1))
    qb = ((cx - off * nx).round().astype(numpy.int64).clip(0, size - 1),
          (cy - off * ny).round().astype(numpy.int64).clip(0, size - 1))
    (La, Lb) = (lum[qa[1], qa[0]], lum[qb[1], qb[0]])
    (xi, yi) = (X.astype(numpy.int64), Y.astype(numpy.int64))
    span = Lb - La
    t = numpy.where(numpy.abs(span) >= 3,
                    (lum[yi, xi] - La) / numpy.where(span == 0, 1, span),
                    (off - u) / (2 * off)).clip(0, 1)
    (ca, cb) = (out[qa[1], qa[0]], out[qb[1], qb[0]])
    out[yi, xi] = ca + t[:, None] * (cb - ca)


def _running_median(vals, n):
    if len(vals) <= n:
        return numpy.repeat(numpy.median(vals, 0)[None], len(vals), 0)
    pad = numpy.pad(vals, ((n // 2, n // 2), (0, 0)), mode="edge")
    win = numpy.stack([pad[i:i + len(vals)] for i in range(n)], 0)
    return numpy.median(win, 0)


def level_seams(image, water, metres_per_px, inside=None):
    """image (PIL, RGB, square) with the capture seams on its water levelled
    out; image itself when there is none. water: float or bool mask of the
    texture (1 = inland water), any square size. metres_per_px: of image.
    inside: (i0, i1, j0, j1) in image pixels, the part of the texture in the
    tile being built (see corrections)."""
    size = image.size[0]
    work = min(WORK_PX, size)
    m_px = metres_per_px * size / work
    wm = numpy.asarray(Image.fromarray(
        (numpy.asarray(water, dtype=numpy.float32) * 255).astype(numpy.uint8),
        "L").resize((work, work), Image.Resampling.BILINEAR)) > 127
    if not wm.any():
        return image
    rgb = numpy.asarray(image.convert("RGB").resize(
        (work, work), Image.Resampling.BOX), dtype=numpy.float32)
    # ice and snow on the water (a frozen lake, its edge against open water)
    # are no water here: neither searched nor shifted
    (mx, mn) = (_smooth(rgb.max(-1), 2), _smooth(rgb.min(-1), 2))
    wm &= ~((mn >= ICE_MIN) | ((mn >= SLUSH_MIN)
                              & ((mx - mn) / numpy.maximum(mx, 1) < 0.2)))
    if not wm.any():
        return image
    seams = find_seams(rgb.mean(-1), wm, m_px)
    if not seams:
        return image
    if inside is not None:
        inside = tuple(int(round(v * work / size)) for v in inside)
    corr = corrections(rgb, wm, seams, m_px, inside)
    if corr is None or not numpy.abs(corr).max() >= 1:
        return image
    if work != size:
        corr = numpy.stack([numpy.asarray(Image.fromarray(
            numpy.ascontiguousarray(corr[..., c]), "F").resize(
            (size, size), Image.Resampling.BILINEAR)) for c in range(3)], -1)
    out = numpy.asarray(image.convert("RGB"), dtype=numpy.float32) + corr
    return Image.fromarray(out.clip(0, 255).round().astype(numpy.uint8))
