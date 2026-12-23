"""Fallback providers for pieces the texture's provider lacks (#117).

Where GO2 drops 2-3 zoom levels (a quarter of the Arctic ZL15 textures
sampled on 2026-11-19) its pieces are a few blocks each, while Arc has
sharp imagery at the asked level; at +82-039 Bing has ZL15 where GO2 has
ZL12. Such a piece is now asked from imagery_fallback (Arc, then Bing)
at the asked level before the provider's own lower levels.
"""
from PIL import Image
import pytest

import O4_Cfg_Vars as CFGV
import O4_Imagery_Utils as IMG
import O4_Tile_Utils as TILE


def provider(code, **extra):
    return {"code": code, "request_type": "tms", "grid_type": "webmercator",
            "url_template": "http://" + code + "/{zoom}/{x}/{y}",
            "tile_size": 256, "resolutions": [1.0] * 25,
            "top_left_corner": [[0, 0]] * 25, **extra}


@pytest.fixture
def servers(monkeypatch):
    """has[code] = finest zoom level with an image; asked = (code, zl)."""
    has = {"T": 15, "A": 99, "B": 99}
    asked = []
    colour = {"T": (10, 0, 0), "A": (0, 10, 0), "B": (0, 0, 10)}

    def request(width, height, url, headers, session):
        (code, zl) = (url.split("/")[2], int(url.split("/")[3]))
        asked.append((code, zl))
        if zl > has[code]:
            return (0, "<Response [404]>")
        return (1, Image.new("RGB", (width, height), colour[code]))

    monkeypatch.setattr(IMG, "http_request_to_image", request)
    monkeypatch.setattr(IMG, "providers_dict", {
        c: provider(c) for c in ("T", "A", "B")})
    monkeypatch.setattr(IMG, "imagery_fallback", ["A", "B"])
    return (has, asked, colour)


def piece(zl=15, code="T"):
    report = IMG.ImageryReport()
    (ok, im) = IMG.get_wmts_image(zl, 100, 100, IMG.providers_dict[code],
                                  None, report)
    return (ok, im.getpixel((0, 0)), report)


def test_provider_has_it(servers):
    (has, asked, colour) = servers
    (ok, px, report) = piece()
    assert ok and px == colour["T"] and asked == [("T", 15)]
    assert not report.fallbacks


def test_first_fallback_before_lower_levels(servers):
    (has, asked, colour) = servers
    has["T"] = 13
    (ok, px, report) = piece()
    assert ok and px == colour["A"]
    assert asked == [("T", 15), ("A", 15)]  # T's ZL14 never asked
    assert report.fallbacks == {"A"} and report.down_sample == 0


def test_second_fallback(servers):
    (has, asked, colour) = servers
    (has["T"], has["A"]) = (13, 14)
    (ok, px, report) = piece()
    assert ok and px == colour["B"] and report.fallbacks == {"B"}
    assert asked == [("T", 15), ("A", 15), ("B", 15)]  # A not asked lower


def test_no_fallback_has_it(servers):
    (has, asked, colour) = servers
    (has["T"], has["A"], has["B"]) = (13, 14, 14)
    (ok, px, report) = piece()
    assert ok and px == colour["T"]
    # the fallbacks only once, at the asked level
    assert asked == [("T", 15), ("A", 15), ("B", 15), ("T", 14), ("T", 13)]
    assert not report.fallbacks and report.down_sample == 2


def test_nobody_has_it(servers):
    (has, asked, colour) = servers
    (has["T"], has["A"], has["B"]) = (-1, -1, -1)
    (ok, px, report) = piece(zl=4)
    assert not ok and px == (255, 255, 255) and report.only_no_data()
    assert asked == [("T", 4), ("A", 4), ("B", 4),
                     ("T", 3), ("T", 2), ("T", 1), ("T", 0)]


def test_off(servers, monkeypatch):
    (has, asked, colour) = servers
    has["T"] = 13
    monkeypatch.setattr(IMG, "imagery_fallback", [])
    (ok, px, report) = piece()
    assert ok and px == colour["T"] and ("A", 15) not in asked


def test_unsuitable_fallbacks_skipped(servers, monkeypatch):
    (has, asked, colour) = servers
    has["T"] = 13
    IMG.providers_dict["W"] = {"code": "W", "request_type": "wms"}
    IMG.providers_dict["Z"] = provider("Z", max_zl=14)
    IMG.providers_dict["S"] = provider("S", tile_size=512)
    has.update(Z=99, S=99)
    monkeypatch.setattr(IMG, "imagery_fallback",
                        ["T", "nope", "W", "Z", "S", "B"])
    (ok, px, report) = piece()
    assert ok and report.fallbacks == {"B"}
    assert [c for (c, _) in asked] == ["T", "B"]


def test_connection_failure_is_no_fallback(servers, monkeypatch):
    (has, asked, colour) = servers
    monkeypatch.setattr(IMG, "http_request_to_image",
                        lambda *a: (0, "Connection failure"))
    (ok, _, report) = piece()
    assert not ok and report.failed == 1 and not report.fallbacks


def test_probe_asks_the_provider_only(servers, monkeypatch):
    (has, asked, colour) = servers
    monkeypatch.setattr(IMG, "combined_providers_dict", {})
    has["T"] = 13
    assert IMG.provider_answers(55, 12, 15, "T") is True
    assert {c for (c, _) in asked} == {"T"}


def test_texture_records_the_fallback(servers, monkeypatch, tmp_path, lines):
    for name in ("incomplete_imgs", "no_data_imgs", "coarse_imgs",
                 "fallback_imgs"):
        monkeypatch.setattr(IMG, name, {})

    def build(tilbox, zl, prov, progress=None, report=None):
        report.fell_back("A")
        report.fell_back("B")
        return (1, Image.new("RGB", (4096, 4096)))

    monkeypatch.setattr(IMG, "build_texture_from_tilbox", build)
    file_dir = tmp_path / "+82-039" / "T_15"
    assert IMG.download_jpeg_ortho(str(file_dir), "a.jpg", 0, 0, 15, "T")
    assert IMG.fallback_imgs == {"+82-039": {"a.jpg": ["A", "B"]}}
    assert IMG.incomplete_imgs == {}


def test_fallback_note(lines):
    class Tile:
        (lat, lon, default_website) = (82, -39, "GO2")

    TILE._note_fallback_imagery(Tile(), {})
    assert not lines
    TILE._note_fallback_imagery(Tile(), {"b.jpg": ["BI"],
                                         "a.jpg": ["Arc", "BI"]})
    assert any("NOTE: 2 texture(s) of tile +82-039 have pieces from Arc, BI"
               in l and "GO2" in l and "a.jpg" in l for l in lines)


def test_setting():
    var = CFGV.cfg_vars["imagery_fallback"]
    assert var["module"] == "IMG" and var["type"] is list
    assert var["default"] == ["Arc", "BI"] == IMG.imagery_fallback
    assert "imagery_fallback" in CFGV.list_app_vars


# #184: a regional fallback (USGS) only inside its fallback_area

def test_fallback_area_outside_skipped(servers, monkeypatch):
    (has, asked, colour) = servers
    has["T"] = 13
    # piece (100, 100) at ZL15 lies near 179 W, 85 N
    IMG.providers_dict["A"]["fallback_area"] = "-129,51,-60,72"
    (ok, px, report) = piece()
    assert ok and px == colour["B"]
    assert ("A", 15) not in asked


def test_fallback_area_inside_used(servers, monkeypatch):
    (has, asked, colour) = servers
    has["T"] = 13
    IMG.providers_dict["A"]["fallback_area"] = "10,0,20,10;-180,80,-170,86"
    (ok, px, report) = piece()
    assert ok and px == colour["A"]


def test_fallback_covers_alaska_boxes():
    usgs = {"fallback_area": "-180,51,-129,72;172,51,180,54"}
    z = 10
    n = 2 ** z

    def tile_of(lon, lat):
        import math
        x = (lon + 180) / 360 * n
        y = (1 - math.log(math.tan(math.radians(lat))
                          + 1 / math.cos(math.radians(lat))) / math.pi) / 2 * n
        return (x, y)
    assert IMG.fallback_covers(usgs, *tile_of(-149.9, 61.2), z)   # Anchorage
    assert IMG.fallback_covers(usgs, *tile_of(173.2, 52.9), z)    # Attu
    assert not IMG.fallback_covers(usgs, *tile_of(-123.1, 49.3), z)  # BC
    assert not IMG.fallback_covers(usgs, *tile_of(14.0, 66.4), z)
    # no area: everywhere; a broken box is ignored
    assert IMG.fallback_covers({}, *tile_of(14.0, 66.4), z)
    assert not IMG.fallback_covers({"fallback_area": "x"},
                                   *tile_of(14.0, 66.4), z)


# #188: a WMS provider in EPSG:3857 (Greenland's GL) as a fallback

def _wms(monkeypatch, answer):
    """Provider A becomes a WMS; its answers come from answer(bbox)."""
    IMG.providers_dict["A"] = {"code": "A", "request_type": "wms",
                               "epsg_code": "3857", "wms_version": "1.1.1",
                               "url_prefix": "http://A/wms?", "layers": "x",
                               "image_type": "jpeg"}
    boxes = []

    def get_wms_image(bbox, width, height, provider, session, report=None):
        boxes.append((tuple(bbox), width, height))
        return (1, answer(width, height))
    monkeypatch.setattr(IMG, "get_wms_image", get_wms_image)
    return boxes


def test_wms_fallback_used(servers, monkeypatch):
    (has, asked, colour) = servers
    has["T"] = 13
    boxes = _wms(monkeypatch, lambda w, h: Image.new("RGB", (w, h), (0, 77, 0)))
    (ok, px, report) = piece()
    assert ok and px == (0, 77, 0)
    assert report.fallbacks == {"A"}
    ((xmin, ymax, xmax, ymin), w, h) = boxes[0]
    assert (w, h) == (256, 256) and xmin < xmax and ymin < ymax
    # the piece's own box: 1/2^15 of the web mercator world wide
    assert xmax - xmin == pytest.approx(2 * 20037508.34 / 2 ** 15, rel=1e-6)


def test_wms_fallback_blank_is_no_data(servers, monkeypatch):
    (has, asked, colour) = servers
    has["T"] = 13
    _wms(monkeypatch, lambda w, h: Image.new("RGB", (w, h), (255, 255, 255)))
    (ok, px, report) = piece()
    assert ok and px == colour["B"]


def test_wms_in_another_projection_skipped(servers, monkeypatch):
    (has, asked, colour) = servers
    has["T"] = 13
    boxes = _wms(monkeypatch, lambda w, h: Image.new("RGB", (w, h), (0, 77, 0)))
    IMG.providers_dict["A"]["epsg_code"] = "4326"
    (ok, px, report) = piece()
    assert px == colour["B"] and not boxes


def test_blank_share():
    im = Image.new("RGBA", (10, 10), (30, 40, 50, 255))
    assert IMG.blank_share(im) == 0
    im.paste((0, 0, 0, 0), (0, 0, 10, 5))
    assert IMG.blank_share(im) == 0.5
    assert IMG.blank_share(Image.new("RGB", (4, 4), (0, 0, 0))) == 1


def test_wrong_size_piece_is_a_failed_piece(monkeypatch):
    # #251: a 1 x 1 answer was pasted at the corner, the rest black
    def request(width, height, url, headers, session):
        return (1, Image.new("RGBA", (1, 1), (0, 0, 0, 0)))

    monkeypatch.setattr(IMG, "http_request_to_image", request)
    monkeypatch.setattr(IMG, "providers_dict", {"T": provider("T")})
    monkeypatch.setattr(IMG, "imagery_fallback", [])
    report = IMG.ImageryReport()
    (ok, im) = IMG.get_wmts_image(15, 100, 100, IMG.providers_dict["T"],
                                  None, report)
    assert not ok and report.failed == 1 and report.no_data == 0
    assert im.size == (256, 256)


def test_failed_choice_piece_is_noted(monkeypatch):
    # #254: a piece choice that lost a candidate to a failed download is
    # noted (#241's NOTE); a 404 is not, nor a fetch outside a choice
    answers = {"fail": (0, "<Response [503]>"), "404": (0, "<Response [404]>")}
    state = {}

    def request(width, height, url, headers, session):
        return answers[state["a"]]

    monkeypatch.setattr(IMG, "http_request_to_image", request)
    monkeypatch.setattr(IMG, "providers_dict", {"T": provider("T")})
    fails = set()
    (IMG._choice_state.fails, IMG._choice_state.kind) = (fails, "snow_free")
    try:
        state["a"] = "404"
        IMG._choice_piece(15, 1, 1, IMG.providers_dict["T"], None,
                          fallback=False, max_down_sample=0)
        assert not fails
        state["a"] = "fail"
        IMG._choice_piece(15, 1, 1, IMG.providers_dict["T"], None,
                          fallback=False, max_down_sample=0)
        assert fails == {"snow_free"}
    finally:
        IMG._choice_state.fails = None
    IMG._choice_piece(15, 1, 1, IMG.providers_dict["T"], None,
                      fallback=False, max_down_sample=0)
