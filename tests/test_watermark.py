"""Google's watermark in GO2 pieces found and removed (#182)."""
import numpy
from PIL import Image

import O4_Imagery_Utils as IMG
import O4_Watermark as WM

RNG = numpy.random.default_rng(182)


def ground(colour=(70, 90, 110), noise=2.0, n=WM.PIECE):
    """Flat ground (water, bog) with JPEG-like grain."""
    g = numpy.array(colour, numpy.float64) + RNG.normal(0, noise, (n, n, 1))
    return g.repeat(3, axis=2) if g.shape[2] == 1 else g


def stamp(g, y, x, k=1.0):
    """g with the mark blended in at top-left (y, x), cut by the border."""
    (th, tw) = WM.TEMPLATE.shape
    a = numpy.zeros(g.shape[:2])
    (y0, x0) = (max(y, 0), max(x, 0))
    (y1, x1) = (min(y + th, g.shape[0]), min(x + tw, g.shape[1]))
    a[y0:y1, x0:x1] = WM.TEMPLATE[y0 - y:y1 - y, x0 - x:x1 - x] \
        * WM.ALPHA_MAX * k
    return g * (1 - a[..., None]) + 255 * a[..., None]


def image(a):
    return Image.fromarray(a.clip(0, 255).round().astype(numpy.uint8))


def test_window_sums_match_the_correlation():
    r = RNG.random((2, WM.PIECE, WM.PIECE))
    rows = WM._FIXED[0]
    slow = numpy.fft.irfft2(
        numpy.fft.rfft2(r, s=WM._FFT)
        * WM._spectrum(numpy.ones(WM.TEMPLATE.shape)), s=WM._FFT
    )[..., :WM._SHAPE[0], :WM._SHAPE[1]][:, rows]
    assert numpy.abs(slow - WM._window_sums(r, rows)).max() < 1e-9


def test_mark_found_where_it_is_and_removed():
    g = ground()
    marked = stamp(g, 8 * 9 + WM.ROW_PHASE, 61)
    assert WM.find(marked.mean(axis=2))[:2] == (8 * 9 + WM.ROW_PHASE, 61)
    (out, n) = WM.remove(image(marked))
    assert n == 1
    out = numpy.asarray(out, numpy.float64)
    before = numpy.abs(marked - g).max()
    after = numpy.abs(out - g).max()
    assert before > 15 and after < 7


def test_mark_cut_by_the_piece_border():
    g = ground(colour=(150, 170, 160))
    marked = stamp(g, 8 * 20 + WM.ROW_PHASE, 200)   # 56 of 105 px inside
    hit = WM.find(marked.mean(axis=2))
    assert hit is not None and hit[:2] == (8 * 20 + WM.ROW_PHASE, 200)
    assert WM.remove(image(marked))[1] == 1


def test_mark_off_the_row_grid_is_not_googles():
    # GO2 draws the text on rows of 8 px: text elsewhere is something else
    g = ground()
    marked = stamp(g, 8 * 9 + WM.ROW_PHASE + 3, 61)
    assert WM.find(marked.mean(axis=2)) is None


def test_no_mark_on_detailed_or_flat_ground():
    # natural detail (smoothed noise) and a perfectly flat placeholder
    rough = numpy.asarray(image(ground(noise=40)).resize((64, 64))
                          .resize((256, 256), Image.Resampling.BICUBIC),
                          numpy.float64)
    flat = numpy.full((256, 256, 3), 120.0)
    for a in (rough, flat, ground()):
        assert WM.find(a.mean(axis=2)) is None
        (out, n) = WM.remove(image(a))
        assert n == 0


def test_every_piece_of_a_texture():
    tex = numpy.concatenate([ground(), stamp(ground(), 15, 20)], axis=1)
    tex = numpy.concatenate([tex, tex[:, ::-1]], axis=0)  # mirrored copy
    (out, n) = WM.remove(image(tex))
    assert n == 1   # the mirrored mark is no mark


def test_only_google_imagery_has_it():
    assert IMG.has_watermark({"url_template": "http://mt{switch:0,1,2,3}"
                              ".google.com/vt/lyrs=s&x={x}&y={y}&z={zoom}"})
    assert not IMG.has_watermark({"url_template": "https://services."
                                  "arcgisonline.com/x/{zoom}/{y}/{x}"})
    assert not IMG.has_watermark({"url_prefix": "https://wms.example/"})


class _Tile:
    lat = 66
    lon = 13


def test_removed_at_conversion_and_noted(monkeypatch):
    go2 = {"url_template": "http://mt0.google.com/vt/lyrs=s&x={x}"}
    marked = image(stamp(ground(), 8 * 9 + WM.ROW_PHASE, 61))
    monkeypatch.setattr(IMG, "watermark_imgs", {})
    monkeypatch.setattr(IMG, "remove_watermarks", False)
    assert IMG._remove_watermarks(_Tile, marked, go2, "a.jpg") is marked
    monkeypatch.setattr(IMG, "remove_watermarks", True)
    arc = {"url_template": "https://services.arcgisonline.com/{zoom}"}
    assert IMG._remove_watermarks(_Tile, marked, arc, "a.jpg") is marked
    out = IMG._remove_watermarks(_Tile, marked, go2, "a.jpg")
    assert out is not marked
    assert IMG.watermark_imgs == {"+66+013": {"a.jpg": 1}}
