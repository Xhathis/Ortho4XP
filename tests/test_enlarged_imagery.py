"""Pieces that are only a lower zoom level enlarged (#171).

GO2 answers over much of the Arctic, Patagonia and Labrador with blurred
blocks (a lower level blown up, marked "(c) Google") where Arc or Bing
have real detail at the asked level. Such a piece is now asked from
imagery_fallback too and replaced by a fallback piece with real detail;
an enlarged fallback piece, or none, keeps the provider's.
"""
import numpy
from PIL import Image, ImageFilter
import pytest

import O4_Imagery_Utils as IMG
from test_imagery_fallback import provider

rng = numpy.random.default_rng(171)


def sharp(size=256):
    """Real detail: noise at every scale over coarse contrast."""
    a = rng.normal(120, 25, (size, size, 3))
    a[: size // 2] += 40
    return Image.fromarray(a.clip(0, 255).astype(numpy.uint8))


def enlarged(size=256, f=4):
    """A small natural-looking image (smooth at its own pixel scale, as
    imagery is) blown up f times, as GO2 serves it."""
    small = sharp(size // f).filter(ImageFilter.GaussianBlur(1.5))
    return small.resize((size, size), Image.Resampling.BICUBIC)


def flat(colour=(20, 40, 90), size=256):
    return Image.new("RGB", (size, size), colour)


def test_is_enlarged():
    assert not IMG.is_enlarged(sharp())
    assert IMG.is_enlarged(enlarged(f=4))
    assert IMG.is_enlarged(enlarged(f=8))
    assert not IMG.is_enlarged(flat())                 # water, no contrast
    assert not IMG.is_enlarged(sharp().convert("P"))   # any mode
    assert not IMG.is_enlarged(enlarged(size=250))     # not judged


def test_smooth_gradient_counts_as_enlarged():
    # Open water with a colour gradient has coarse contrast and no detail:
    # judged enlarged, so a fallback is asked, and kept only if it has
    # detail (see test_enlarged_fallback_does_not_count).
    g = numpy.tile(numpy.linspace(40, 140, 256), (256, 1))
    im = Image.fromarray(numpy.dstack([g, g, g]).astype(numpy.uint8))
    assert IMG.is_enlarged(im)


def test_sharp_floes_on_smooth_sea_are_not_enlarged():
    # Dark sea with a few sharp ice floes (+58-066, 19392_20800): the mean
    # detail is low and the floes give coarse contrast, but their sharp
    # edges cannot survive enlarging. Taking a fallback of another date
    # there would turn the floes into ghost blobs.
    a = numpy.full((256, 256, 3), (30, 50, 80), dtype=numpy.float64)
    a += rng.normal(0, 0.4, a.shape)
    (yy, xx) = numpy.ogrid[:256, :256]
    for (y, x, r) in ((40, 60, 9), (120, 180, 14), (200, 90, 7), (90, 120, 5)):
        a[(yy - y) ** 2 + (xx - x) ** 2 <= r * r] = (235, 240, 245)
    im = Image.fromarray(a.clip(0, 255).astype(numpy.uint8))
    (detail, coarse) = IMG._detail_and_contrast(im)[:2]
    assert detail < IMG.ENLARGED_DETAIL and coarse >= IMG.ENLARGED_CONTRAST
    assert not IMG.is_enlarged(im)


@pytest.fixture
def servers(monkeypatch):
    """kind[code] = "sharp" | "enlarged" | "flat" | "404"; asked = codes."""
    kind = {"T": "enlarged", "A": "sharp", "B": "sharp"}
    asked = []
    made = {"sharp": sharp(), "enlarged": enlarged(), "flat": flat()}

    def request(width, height, url, headers, session):
        code = url.split("/")[2]
        asked.append(code)
        if kind[code] == "404":
            return (0, "<Response [404]>")
        return (1, made[kind[code]].copy())

    monkeypatch.setattr(IMG, "http_request_to_image", request)
    monkeypatch.setattr(IMG, "providers_dict", {
        c: provider(c) for c in ("T", "A", "B")})
    monkeypatch.setattr(IMG, "imagery_fallback", ["A", "B"])
    return (kind, asked, made)


def get(code="T", fallback=True, takes=True):
    report = IMG.ImageryReport()
    report.takes_offers = takes
    (ok, im) = IMG.get_wmts_image(15, 100, 100, IMG.providers_dict[code],
                                  None, report, fallback=fallback)
    return (ok, im, report)


def same(a, b):
    return numpy.array_equal(numpy.asarray(a.convert("RGB")),
                             numpy.asarray(b.convert("RGB")))


def offered(report):
    return [(x, y, code) for (x, y, code, _, _) in report.offers]


def test_enlarged_piece_offers_the_sharp_fallback(servers):
    # The piece itself stays the provider's; the texture decides.
    (kind, asked, made) = servers
    (ok, im, report) = get()
    assert ok and same(im, made["enlarged"]) and not report.fallbacks
    assert offered(report) == [(100, 100, "A")]
    assert same(report.offers[0][3], made["sharp"])
    assert asked == ["T", "A"] and report.down_sample == 0


def test_second_fallback_when_first_is_enlarged_too(servers):
    (kind, asked, made) = servers
    kind["A"] = "enlarged"
    (ok, im, report) = get()
    assert offered(report) == [(100, 100, "B")] and asked == ["T", "A", "B"]


def test_enlarged_fallback_does_not_count(servers):
    (kind, asked, made) = servers
    kind["A"] = kind["B"] = "enlarged"
    (ok, im, report) = get()
    assert ok and same(im, made["enlarged"]) and not report.offers
    assert asked == ["T", "A", "B"]          # no lower level asked


def test_flat_fallback_does_not_count(servers):
    # A flat piece (Esri's grey "no data yet" placeholder) is not
    # enlarged, but has no detail either.
    (kind, asked, made) = servers
    (kind["A"], kind["B"]) = ("flat", "404")
    (ok, im, report) = get()
    assert ok and not report.offers and asked == ["T", "A", "B"]


def test_has_detail():
    assert IMG.has_detail(sharp())
    assert not IMG.has_detail(enlarged())
    assert not IMG.has_detail(flat())
    assert not IMG.has_detail(sharp(size=250))


def test_sharp_piece_asks_nobody_else(servers):
    (kind, asked, made) = servers
    kind["T"] = "sharp"
    (ok, im, report) = get()
    assert ok and same(im, made["sharp"]) and asked == ["T"]
    assert not report.offers


def test_flat_piece_asks_nobody_else(servers):
    (kind, asked, made) = servers
    kind["T"] = "flat"
    (ok, im, report) = get()
    assert ok and asked == ["T"] and not report.offers


def test_no_fallback_asked_when_off(servers, monkeypatch):
    (kind, asked, made) = servers
    monkeypatch.setattr(IMG, "imagery_fallback", [])
    (ok, im, report) = get()
    assert ok and asked == ["T"] and not report.offers


def test_no_offer_for_a_caller_that_does_not_take_them(servers):
    # warped textures (build_texture_from_bbox_and_size), probes: no
    # extra requests
    (kind, asked, made) = servers
    (ok, im, report) = get(takes=False)
    assert asked == ["T"] and not report.offers
    (ok, im) = IMG.get_wmts_image(15, 100, 100, IMG.providers_dict["T"], None)
    assert asked == ["T", "T"]


def test_fallback_pieces_are_never_judged_again(servers):
    # A fallback is asked with fallback=False: its own enlarged pieces
    # are not sent on to other providers.
    (kind, asked, made) = servers
    kind["A"] = "enlarged"
    (ok, im, report) = get("A", fallback=False)
    assert ok and same(im, made["enlarged"]) and asked == ["A"]


def test_colour_matched_keeps_detail_takes_colours():
    fb = sharp()
    own = Image.new("RGB", (256, 256), (60, 90, 30))
    m = IMG.colour_matched(fb, own)
    assert IMG.colour_difference(m, own) < 2
    assert IMG.colour_difference(fb, own) > 40
    assert IMG.has_detail(m)
    # the fine detail is the fallback's
    (a, b) = (numpy.asarray(x, dtype=float) - IMG._coarse_colours(x, x.size)
              for x in (fb, m))
    assert numpy.corrcoef(a.ravel(), b.ravel())[0, 1] > 0.95


def tinted(im, rgb):
    a = numpy.asarray(im, dtype=numpy.float32) + numpy.array(rgb, dtype=numpy.float32)
    return Image.fromarray(a.clip(0, 255).astype(numpy.uint8))


def test_texture_takes_offers_when_colours_agree():
    big = Image.new("RGB", (512, 512))
    own = enlarged()
    report = IMG.ImageryReport()
    report.offer(11, 20, "A", tinted(sharp(), (5, 5, 5)), own)
    report.offer(10, 21, "B", sharp(), own)
    assert report.take_offers(big, 10, 20, 256) == 2
    assert report.fallbacks == {"A", "B"} and not report.offers
    piece = big.crop((256, 0, 512, 256))
    assert IMG.has_detail(piece) and IMG.colour_difference(piece, own) < 3
    assert not numpy.asarray(big.crop((0, 0, 256, 256))).any()  # untouched


def test_texture_refuses_offers_of_another_season():
    big = Image.new("RGB", (512, 512))
    own = enlarged()
    report = IMG.ImageryReport()
    snow = tinted(sharp(), (120, 120, 120))
    report.offer(10, 20, "A", snow, own)
    report.offer(11, 20, "A", snow, own)
    report.offer(10, 21, "A", sharp(), own)   # one close piece: still no
    assert report.take_offers(big, 10, 20, 256) == 0
    assert not report.fallbacks and not report.offers
    assert not numpy.asarray(big).any()


def test_texture_from_tilbox_swaps_the_enlarged_pieces(servers, monkeypatch):
    (kind, asked, made) = servers
    monkeypatch.setattr(IMG, "_max_threads", lambda provider: 1)
    report = IMG.ImageryReport()
    (ok, big) = IMG.build_texture_from_tilbox(
        (100, 100, 102, 101), 15, IMG.providers_dict["T"], report=report)
    assert ok and report.fallbacks == {"A"}
    for x in (0, 256):
        piece = big.crop((x, 0, x + 256, 256))
        assert IMG.has_detail(piece)
        assert IMG.colour_difference(piece, made["enlarged"]) < 3
