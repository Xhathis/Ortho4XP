"""#262: the airport smoothing is ramped back to the elevation from the
tile's own edge, not the array's (Viewfinder carries a 36-sample margin)."""
import numpy

import O4_Airport_Utils as APT


def _old(before, after, pix):
    a = numpy.array(after)
    for i in range(pix):
        a[i] = i / pix * a[i] + (pix - i) / pix * before[i]
        a[-i - 1] = i / pix * a[-i - 1] + (pix - i) / pix * before[-i - 1]
    for i in range(pix):
        a[:, i] = i / pix * a[:, i] + (pix - i) / pix * before[:, i]
        a[:, -i - 1] = i / pix * a[:, -i - 1] + (pix - i) / pix * before[:, -i - 1]
    return a


def test_no_margin_is_as_before():
    rng = numpy.random.default_rng(1)
    before = rng.normal(size=(41, 41))
    after = rng.normal(size=(41, 41))
    new = APT.keep_tile_edge(before, after, 5, 0.0, 1.0, 0.0, 1.0)
    assert numpy.allclose(new, _old(before, after, 5))


def test_margin_keeps_the_tile_edge_line():
    # 40 intervals over the tile, 4 samples of margin each side
    n, m = 40, 4
    step = 1.0 / n
    (x0, x1) = (-m * step, 1 + m * step)
    rng = numpy.random.default_rng(2)
    before = rng.normal(size=(n + 2 * m + 1, n + 2 * m + 1))
    after = before + 10.0
    new = APT.keep_tile_edge(before, after, 5, x0, x1, x0, x1)
    for idx in (m, m + n):  # the tile's edge rows and columns
        assert numpy.allclose(new[idx], before[idx])
        assert numpy.allclose(new[:, idx], before[:, idx])
    assert numpy.allclose(new[:m], before[:m])  # the margin
    c = m + n // 2
    assert numpy.isclose(new[c, c], after[c, c])  # well inside
