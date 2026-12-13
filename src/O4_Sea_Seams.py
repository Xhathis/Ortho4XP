"""Capture seams levelled out on sea water (#192).

Since #187 X-Plane shows the photo on shallow banks, and with it the seams
between the captures GO2 mosaics: straight edges between two water colours.
The worst seen: a pale L in the Sea of Abaco (+26-078, flown 2026-12-13),
30-60 levels lighter and half as saturated as the bank around it - a hazy
capture, where Arc@, Arc and BI all have a cloud, so no other provider has
a better photo there. Its edges lie on no tile grid (one 12 px off GO2's
z18 grid), so they are found as #183 finds them on lakes: straight lines,
any position, water on both sides (O4_Lake_Seams.find_seams).

#183 then cuts the lake into pieces along the seams and levels each piece;
on the sea a capture's outline is rarely found whole (the L: 4 of its 6
sides), and an open outline leaves the capture joined to the sea around it,
so nothing moves. Here the levelling is done in the gradient domain
instead: on a grid of CELL_M cells a colour offset per cell is solved for
(least squares, exactly, by a sine transform) that cancels the jump
measured across each seam and changes nothing across any other cell
border, with the texture's border held at 0: a closed outline moves its
inside as a whole, the sea around it keeps its colour, and two textures
still meet where they did (a pull to 0 everywhere, as first done, let a
block's middle sag back to its old colour 500 m in and split each step
between its two sides; the borders of the flown textures moved by 5-10
levels). An uneven haze bends the offset from one edge to the other (the
L lifts the bank by 55 on its left edge, 85 on its right); a gap in an
outline only softens the step near the gap. On the seam itself the
offset changes where the photo does (O4_Lake_Seams._ramp): GO2 blends its
seams over a few pixels.

Pure numpy and PIL, no I/O: O4_Imagery_Utils gives the texture and its
water.
"""

import math

import numpy
from PIL import Image

import O4_Lake_Seams as LS

CELL_M = 20.0  # cell size of the solve (8 px of a ZL16 texture at 26 N)
SAMPLE_M = 15.0  # spacing of the colour steps measured along a seam
STEP = 5.0  # least step of a seam searched (lakes: 8): the bank's fainter
# captures, 5-10 levels apart, print as lines in X-Plane (Treasure Cay)
SAME_SIGN = 0.75  # share of a seam's samples stepping the way its median
# does: a capture's step is the same all along it, a natural edge's (surf
# on a reef, the shore of +26-078's north coast) changes size and sign,
# and its correction printed as stripes across the surf
CLOUD_MIN = 170.0  # water this bright in each of R, G, B is a cloud (the
# Abaco L's haze stays under 160, cloud cores reach 175-190): neither
# searched nor measured, CLOUD_M around it included (its soft edge); the
# step across a cloud's edge is no colour of the water, and its correction
# leaked into the sea beside the cloud strip as a light band
CLOUD_M = 50.0
MIN_M = 120.0  # least length of a seam searched (lakes: 250) and the
LINES = 120  # candidate lines tested (lakes: 40): a block's short closing
# edge (the Abaco L's foot, 260 m) left unfound let its correction fade out
# past the block's end, 13 of its 50 levels short
CONTINUE_SHARE = 0.5  # a seam drawn on to a corner goes on while its step
# keeps its sign and at least this share of the found part's (median)
COPY_M = 2 * (LS.RAMP_M + LS.FLANK_M)  # a seam alongside a stronger one,
# both ends this near its line, measures part of the same step: its flank
# reaches RAMP_M + FLANK_M off it and still takes in the far side of the
# edge's flank (copies 40-53 m off the Abaco L's edges, some tilted across
# the blend, measured 20-85 % of its step; the jumps added up, the L came
# out 18 levels too dark and the sea beside it as much too light). Two
# captures stepping the same way this close are levelled as one step
SHORE_M = 60.0  # a seam with more than SHORE_SHARE of its samples within
SHORE_SHARE = 0.5  # this of land runs along a coast: no capture's


def _apply(o):
    """L o, L the Laplacian of the cell grid with a ring of cells kept at
    0 around it (o: (n, m, 3))."""
    out = 4 * o
    out[:, :-1] -= o[:, 1:]
    out[:, 1:] -= o[:, :-1]
    out[:-1, :] -= o[1:, :]
    out[1:, :] -= o[:-1, :]
    return out


def _odd(a, axis):
    """a extended to period 2 (k + 1) along axis: 0, a, 0, -a reversed."""
    z = numpy.zeros_like(numpy.take(a, [0], axis=axis))
    return numpy.concatenate((z, a, z, -numpy.flip(a, axis)), axis)


def _solve(rhs):
    """x with L x = rhs (rhs: (n, m, 3)), exactly: L, the Laplacian with
    the texture's border held at 0, is diagonal in the sine basis, done
    here as the FFT of the grid extended odd both ways (numpy has no DST);
    conjugate gradients took 250 steps and still left a block's middle
    sagging."""
    (n, m) = rhs.shape[:2]
    ext = _odd(_odd(rhs, 0), 1)
    f = numpy.fft.rfft2(ext, axes=(0, 1))
    ky = 2 - 2 * numpy.cos(numpy.pi * numpy.arange(2 * n + 2) / (n + 1))
    kx = 2 - 2 * numpy.cos(numpy.pi * numpy.arange(m + 2) / (m + 1))
    lam = ky[:, None] + kx[None, :]
    lam[0, 0] = 1.0  # the odd extension has no mean
    f /= lam[..., None]
    return numpy.fft.irfft2(f, s=ext.shape[:2], axes=(0, 1))[1:n + 1,
                                                            1:m + 1]


def _rhs(n, jh, jv):
    """The right side of the normal equations of the jumps on an n x n
    grid: minimise sum (o_b - o_a + j)^2 + pull^2 o^2 (b right of or below
    a), so the step j across a seam is cancelled."""
    rhs = numpy.zeros((n, n, 3))
    rhs[:, :-1] += jh
    rhs[:, 1:] -= jh
    rhs[:-1, :] += jv
    rhs[1:, :] -= jv
    return rhs


def seam_jumps(rgb, seams, m_px):
    """[(xs, ys, nx, ny, d)] per seam (None for one too short): sample
    points (work px) along it, its unit normal and the colour step d (n, 3)
    from the -normal side to the +normal side, measured on flanks off the
    blend as #183 does."""
    size = rgb.shape[0]
    g = int(round(LS.RAMP_M / m_px)) + 2
    k = max(2, int(round(LS.FLANK_M / m_px)))
    off = g + k / 2
    col = numpy.stack([LS._smooth(numpy.ascontiguousarray(rgb[..., c]),
                                  max(1, k // 2)) for c in range(3)], -1)
    step = max(1, int(round(SAMPLE_M / m_px)))
    out = []
    for (x0, y0, x1, y1) in (s[:4] for s in seams):
        length = math.hypot(x1 - x0, y1 - y0)
        if length < 1:
            out.append(None)
            continue
        (ux, uy) = ((x1 - x0) / length, (y1 - y0) / length)
        (nx, ny) = (-uy, ux)
        t = numpy.arange(0, length, step)
        (x, y) = (x0 + ux * t, y0 + uy * t)
        ax = (x - nx * off).round().astype(numpy.int64)
        ay = (y - ny * off).round().astype(numpy.int64)
        bx = (x + nx * off).round().astype(numpy.int64)
        by = (y + ny * off).round().astype(numpy.int64)
        ok = ((ax >= 0) & (ax < size) & (ay >= 0) & (ay < size)
              & (bx >= 0) & (bx < size) & (by >= 0) & (by < size))
        if ok.sum() < 2:
            out.append(None)
            continue
        (x, y, ax, ay, bx, by) = (v[ok] for v in (x, y, ax, ay, bx, by))
        d = LS._running_median(col[by, bx] - col[ay, ax], 5)
        out.append((x, y, nx, ny, d))
    return out


def capture_seams(seams, jumps, water, m_px):
    """The seams that are capture seams: their step keeps its sign along
    them (SAME_SIGN) and they do not run along a coast (SHORE_M)."""
    r = max(1, int(round(SHORE_M / m_px)))
    near_land = LS._smooth((~water).astype(numpy.float32), r) > 0
    size = water.shape[0]
    out = []
    for (seam, j) in zip(seams, jumps):
        if j is None:
            continue
        (x, y, _, _, d) = j
        lum = d.mean(-1)
        med = numpy.median(lum)
        if abs(med) < 1 or (numpy.sign(lum) == numpy.sign(med)).mean() \
                < SAME_SIGN:
            continue
        (xi, yi) = (x.round().astype(int).clip(0, size - 1),
                    y.round().astype(int).clip(0, size - 1))
        if near_land[yi, xi].mean() > SHORE_SHARE:
            continue
        out.append(seam)
    return out


def one_per_edge(seams, m_px):
    """The seams less the copies of one edge: a seam whose two ends both lie
    within COPY_M of a stronger seam's line, stepping the same way, is a
    slightly tilted or shifted copy found on the far side of the blend
    (find_seams claims only along each line it walks); each copy measured
    and ramped part of the step on a line beside the edge, and the parts
    added up. The strongest stays: its line runs through the middle of the
    blend, where the whole step is measured (the Abaco L's foot was found
    as a 330 m line on the edge, step 71, and a 530 m one 20 px inside the
    blend, step 32: keeping the longer left the foot 12 levels light). A
    copy reaching further along the edge, or ending within COPY_M of the
    kept line's end, draws that line on over its own length."""
    w = COPY_M / m_px
    kept = []
    for s in sorted(seams, key=lambda s: (-abs(s[4]), -math.hypot(
            s[2] - s[0], s[3] - s[1]))):
        for (i, k) in enumerate(kept):
            length = math.hypot(k[2] - k[0], k[3] - k[1])
            (ux, uy) = ((k[2] - k[0]) / length, (k[3] - k[1]) / length)
            # a step is signed from the seam's right to its left: a seam
            # walked the other way has the sign of the same step turned
            way = (s[2] - s[0]) * ux + (s[3] - s[1]) * uy
            if numpy.sign(s[4]) * (1 if way >= 0 else -1) \
                    != numpy.sign(k[4]):
                continue
            ts = []
            for (x, y) in ((s[0], s[1]), (s[2], s[3])):
                if abs(-(x - k[0]) * uy + (y - k[1]) * ux) > w:
                    break
                ts.append((x - k[0]) * ux + (y - k[1]) * uy)
            else:
                if max(ts) < -w or min(ts) > length + w:
                    continue  # on the same line, but a stretch apart
                (t0, t1) = (min(0.0, min(ts)), max(length, max(ts)))
                kept[i] = (k[0] + ux * t0, k[1] + uy * t0,
                           k[0] + ux * t1, k[1] + uy * t1) + tuple(k[4:])
                break
        else:
            kept.append(s)
    return kept


def continue_seams(seams, lines, rgb, m_px):
    """(jumps, ramps): the steps along each seam's line drawn on by LS._cut
    (lines, in _cut's order: strongest seam first) and the part of the line
    to ramp. The found part keeps its measured step; the extension keeps
    it only while the step does (same sign, at least CONTINUE_SHARE of the
    seam's), and says no step from there on: drawn into water where the
    capture's edge has ended, a measured step is the water's own colour
    change, and the ramp printed it as a sharp line (Abaco bank)."""
    jumps = []
    ramps = []
    for (seam, line, j) in zip(sorted(seams, key=lambda s: -abs(s[4])),
                               lines, seam_jumps(rgb, lines, m_px)):
        if j is None:
            continue
        (x0, y0, x1, y1) = line[:4]
        length = math.hypot(x1 - x0, y1 - y0)
        (ux, uy) = ((x1 - x0) / length, (y1 - y0) / length)
        (x, y, nx, ny, d) = j
        t = (x - x0) * ux + (y - y0) * uy
        ends = sorted(((seam[0] - x0) * ux + (seam[1] - y0) * uy,
                       (seam[2] - x0) * ux + (seam[3] - y0) * uy))
        found = (t >= ends[0] - 1) & (t <= ends[1] + 1)
        lum = d.mean(-1)
        if not found.any():
            continue
        med = numpy.median(lum[found])
        same = (numpy.sign(lum) == numpy.sign(med)) \
            & (numpy.abs(lum) >= CONTINUE_SHARE * abs(med))
        keep = found.copy()
        idx = numpy.flatnonzero(found)
        for i in range(idx[-1] + 1, len(t)):
            if not same[i]:
                break
            keep[i] = True
        for i in range(idx[0] - 1, -1, -1):
            if not same[i]:
                break
            keep[i] = True
        d = numpy.where(keep[:, None], d, 0)
        jumps.append((x, y, nx, ny, d))
        (ta, tb) = (t[keep].min(), t[keep].max())
        ramps.append((x0 + ux * ta, y0 + uy * ta, x0 + ux * tb, y0 + uy * tb))
    return (jumps, ramps)


def offsets(size, jumps, cell):
    """(n, n, 3) offsets on the grid of cell work px (n = size // cell)
    that cancel the jumps across the cell borders the seams cross."""
    n = size // cell
    jh = numpy.zeros((n, n - 1, 3))
    jv = numpy.zeros((n - 1, n, 3))
    for (x, y, nx, ny, d) in (j for j in jumps if j is not None):
        (cx, cy) = (x / cell - 0.5, y / cell - 0.5)
        if abs(nx) >= abs(ny):  # a near vertical seam: borders left-right
            (i, j) = (numpy.floor(cx).astype(int), cy.round().astype(int))
            ok = (i >= 0) & (i < n - 1) & (j >= 0) & (j < n)
            # d is from -normal to +normal; jh is right minus left
            jh[j[ok], i[ok]] = d[ok] * (1 if nx > 0 else -1)
        else:
            (i, j) = (cx.round().astype(int), numpy.floor(cy).astype(int))
            ok = (i >= 0) & (i < n) & (j >= 0) & (j < n - 1)
            jv[j[ok], i[ok]] = d[ok] * (1 if ny > 0 else -1)
    rhs = _rhs(n, jh, jv).astype(numpy.float32)
    if not rhs.any():
        return numpy.zeros((n, n, 3))
    return _solve(rhs)


def level_seams(image, water, metres_per_px, ice=True):
    """image (PIL, RGB, square) with the capture seams on its sea water
    levelled out; image itself when there is none. water: float or bool
    mask of the texture (1 = sea), any square size. metres_per_px: of
    image. ice: pale grey water may be ice or slush (#183) and is not
    searched; False where no snow is possible (#191): the Abaco haze is as
    pale."""
    size = image.size[0]
    work = min(LS.WORK_PX, size)
    m_px = metres_per_px * size / work
    wm = numpy.asarray(Image.fromarray(
        (numpy.asarray(water, dtype=numpy.float32) * 255).astype(numpy.uint8),
        "L").resize((work, work), Image.Resampling.BILINEAR)) > 127
    if not wm.any():
        return image
    rgb = numpy.asarray(image.convert("RGB").resize(
        (work, work), Image.Resampling.BOX), dtype=numpy.float32)
    (mx, mn) = (LS._smooth(rgb.max(-1), 2), LS._smooth(rgb.min(-1), 2))
    cloud = LS._smooth((mn >= CLOUD_MIN).astype(numpy.float32),
                       max(1, int(round(CLOUD_M / m_px)))) > 0
    wm &= ~cloud
    if ice:
        wm &= ~((mn >= LS.ICE_MIN) | ((mn >= LS.SLUSH_MIN)
                                      & ((mx - mn) / numpy.maximum(mx, 1)
                                         < 0.2)))
    if not wm.any():
        return image
    lum = rgb.mean(-1)
    seams = LS.find_seams(lum, wm, m_px, STEP, MIN_M, LINES)
    seams = capture_seams(seams, seam_jumps(rgb, seams, m_px), wm, m_px)
    seams = one_per_edge(seams, m_px)
    if not seams:
        return image
    # a seam found ends short of the corner where it meets the next one
    # (the Hough search needs both flanks): drawn on to it or to the shore,
    # as on lakes, so that a block's outline closes
    (lines, _) = LS._cut(seams, wm, m_px)
    (jumps, ramps) = continue_seams(seams, lines, rgb, m_px)
    cell = max(2, int(round(CELL_M / m_px)))
    o = offsets(work, jumps, cell)
    n = o.shape[0]
    if not numpy.abs(o).max() >= 1:
        return image
    corr = numpy.stack([numpy.asarray(Image.fromarray(
        o[..., c].astype(numpy.float32), "F").resize(
        (n * cell, n * cell), Image.Resampling.BILINEAR)) for c in range(3)],
        -1)
    if n * cell < work:
        corr = numpy.pad(corr, ((0, work - n * cell), (0, work - n * cell),
                                (0, 0)), mode="edge")
    corr = numpy.ascontiguousarray(corr)
    g = int(round(LS.RAMP_M / m_px)) + 2
    k = max(2, int(round(LS.FLANK_M / m_px)))
    smooth_lum = LS._smooth(lum, 1)
    for line in ramps:
        LS._ramp(corr, smooth_lum, line, g + cell, g + cell + k / 2)
    if work != size:
        corr = numpy.stack([numpy.asarray(Image.fromarray(
            numpy.ascontiguousarray(corr[..., c]), "F").resize(
            (size, size), Image.Resampling.BILINEAR)) for c in range(3)], -1)
    out = numpy.asarray(image.convert("RGB"), dtype=numpy.float32) + corr
    return Image.fromarray(out.clip(0, 255).round().astype(numpy.uint8))
