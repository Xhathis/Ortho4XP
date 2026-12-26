"""The airport covers of step 3 take every landing place, and those of the
next tile too (#287). Lake Waihola, 46.0 S 170.09 E: a strip 4 km south of
the border was covered at ZL18 up to the border and at ZL16 beyond it."""
import bz2
import os
import types

import pytest

import O4_Airport_Cover as ACOV
import O4_DSF_Utils as DSF
import O4_File_Names as FNAMES
import O4_OSM_Extract as EXTRACT
import O4_Overlay_Utils as OVL
import O4_UI_Utils as UI
import O4_XP_Airports as XPAPT


def osm(nodes=(), ways=()):
    """nodes: [(lat, lon, tags)]; ways: [([(lat, lon)], tags)]"""
    out = ['<?xml version="1.0" encoding="UTF-8"?>', '<osm version="0.6">']
    (n, body) = (0, [])

    def tag(tags):
        return [f'    <tag k="{k}" v="{v}"/>' for (k, v) in tags.items()]

    for (la, lo, tags) in nodes:
        n += 1
        out += [f'  <node id="{n}" lat="{la}" lon="{lo}" version="1">',
                *tag(tags), "  </node>"]
    for (w, (pts, tags)) in enumerate(ways):
        body.append(f'  <way id="{w + 1}" version="1">')
        for (la, lo) in pts:
            n += 1
            out.append(f'  <node id="{n}" lat="{la}" lon="{lo}" version="1"/>')
            body.append(f'    <nd ref="{n}"/>')
        body += [*tag(tags), "  </way>"]
    return "\n".join(out + body + ["</osm>", ""])


def store(lat, lon, text, path=None):
    path = path or FNAMES.osm_cached(lat, lon, "airports")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with bz2.open(path, "wt", encoding="utf-8") as f:
        f.write(text)
    return path


@pytest.fixture(autouse=True)
def folders(tmp_path, monkeypatch):
    monkeypatch.setattr(FNAMES, "OSM_dir", str(tmp_path / "osm"))
    monkeypatch.setattr(FNAMES, "Tmp_dir", str(tmp_path / "tmp"))
    monkeypatch.setattr(OVL, "custom_overlay_src", "")
    monkeypatch.setattr(OVL, "custom_overlay_src_alternate", "")
    monkeypatch.setattr(UI, "red_flag", False)


def tile_at(lat, lon, cover="True"):
    return types.SimpleNamespace(
        lat=lat, lon=lon, zone_list=[], default_zl=16, default_website="GO2",
        mesh_zl=18, build_dir="nowhere", cover_airports_with_highres=cover,
        cover_extent=3.0, cover_zl=18, cover_sea=False)


def covered(tile):
    return {k for (k, v) in DSF.zone_list_to_ortho_dico(tile).items()
            if v[2] == 18}


STRIP = ([(-46.0368, 170.088), (-46.0361, 170.092)], {"aeroway": "runway"})


@pytest.mark.parametrize("strip, north, south", [
    (STRIP, (-46, 170), (-47, 170)),
    (([(-45.5, 170.002), (-45.5, 170.008)], {"aeroway": "runway"}),
     (-46, 169), (-46, 170)),
])
def test_a_cover_goes_on_in_the_next_tile(strip, north, south):
    store(*north, osm(ways=[strip] if north == (-46, 170) and
                      strip is not STRIP else []))
    store(*south, osm(ways=[strip]))
    dicos = [DSF.zone_list_to_ortho_dico(tile_at(*t)) for t in (north, south)]
    shared = dicos[0].keys() & dicos[1].keys()
    assert any(dicos[0][k][2] == 18 for k in shared)
    assert all(dicos[0][k] == dicos[1][k] for k in shared)
    if strip is not STRIP:  # 200 m from the border: well into the next tile
        assert any(v[2] == 18
                   for (k, v) in dicos[1].items() if k not in shared)
        assert any(v[2] == 18
                   for (k, v) in dicos[0].items() if k not in shared)


@pytest.mark.parametrize("kind", ["helipad", "heliport", "airstrip",
                                  "aerodrome"])
def test_a_place_mapped_as_a_point_is_covered(kind):
    store(-46, 170, osm(nodes=[(-45.5, 170.5, {"aeroway": kind})]))
    assert covered(tile_at(-46, 170))


def test_a_helipad_area_and_a_small_field_are_covered():
    for (tag, d) in (("helipad", 0.0002), ("aerodrome", 0.0004)):
        ring = [(-45.5, 170.5), (-45.5, 170.5 + d), (-45.5 + d, 170.5 + d),
                (-45.5, 170.5)]
        store(-46, 170, osm(ways=[(ring, {"aeroway": tag})]))
        assert covered(tile_at(-46, 170))


def test_what_is_no_landing_place_is_not_covered():
    store(-46, 170, osm(nodes=[
        (-45.5, 170.5, {"aeroway": "windsock"}),
        (-45.4, 170.5, {"aeroway": "navigationaid"}),
        (-45.3, 170.5, {"abandoned:aeroway": "airstrip"})]))
    assert not covered(tile_at(-46, 170))


def test_icao_keeps_airports_with_a_code_and_their_runways():
    ring = [(-45.93, 170.18), (-45.93, 170.21), (-45.92, 170.21),
            (-45.93, 170.18)]
    store(-46, 170, osm(
        nodes=[(-45.2, 170.5, {"aeroway": "helipad"})],
        ways=[(ring, {"aeroway": "aerodrome", "icao": "NZDN"}),
              ([(-45.93, 170.22), (-45.92, 170.225)], {"aeroway": "runway"}),
              ([(-45.5, 170.5), (-45.5, 170.51)], {"aeroway": "runway"})]))
    boxes = ACOV.cover_boxes(tile_at(-46, 170, "ICAO"))
    assert len(boxes) == 2
    assert all(b[0] < -45.9 for b in boxes)


def test_a_newer_prepared_answer_is_read_and_left(tmp_path):
    old = store(-47, 170, osm())
    os.utime(old, (1, 1))
    store(-46, 170, osm())
    answer = store(-47, 170, osm(ways=[STRIP]),
                   EXTRACT.answer_path(-47, 170, "airports"))
    assert covered(tile_at(-46, 170))
    assert os.path.isfile(answer)


def test_across_the_antimeridian():
    pad = {"aeroway": "helipad"}
    store(-17, 179, osm(nodes=[(-16.5, 179.99, pad)]))
    store(-17, -180, osm())
    assert covered(tile_at(-17, -180))
    store(-17, 179, osm())
    store(-17, -180, osm(nodes=[(-16.5, -179.99, pad)]))
    assert covered(tile_at(-17, 179))


APT = """I
1200 Generated

1 25 0 0 XSTR Bush strip
100 20.00 3 0 0.00 0 0 0 04 -45.5000 170.5000 0 0 0 0 0 0 22 -45.4950 170.5050 0 0 0 0 0 0
16 0 0 0 XSEA Lake base
101 49 1 08 -45.3000 170.3000 26 -45.3010 170.3100
17 0 0 0 XHEL Hospital
102 H1 -45.2000 170.2000 0.00 10.00 10.00 1 0 0 0.00 0
1 25 0 0 XOLD [X] Closed field
100 20.00 3 0 0.00 0 0 0 04 -45.1 170.1 0 0 0 0 0 0 22 -45.1 170.2 0 0 0 0 0 0
99
"""


def test_apt_dat_strips_water_runways_and_helipads():
    assert XPAPT.parse_landing_places(APT.splitlines()) == [
        [-45.5, 170.5, -45.495, 170.505],
        [-45.301, 170.3, -45.3, 170.31],
        [-45.2, 170.2, -45.2, 170.2],
    ]


def xplane(tmp_path, monkeypatch, text):
    scenery = tmp_path / "Global Scenery"
    (scenery / "X-Plane 12 Global Scenery").mkdir(parents=True)
    nav = scenery / "Global Airports" / "Earth nav data"
    nav.mkdir(parents=True)
    if text:
        (nav / "apt.dat").write_text(text)
    monkeypatch.setattr(OVL, "custom_overlay_src",
                        str(scenery / "X-Plane 12 Global Scenery"))


def test_a_place_only_x_plane_knows_is_covered(tmp_path, monkeypatch):
    store(-46, 170, osm())
    xplane(tmp_path, monkeypatch, APT)
    assert len(ACOV.cover_boxes(tile_at(-46, 170))) == 3
    assert covered(tile_at(-46, 170))
    assert not UI.red_flag


def test_an_apt_dat_that_is_gone_stops_the_tile(tmp_path, monkeypatch):
    store(-46, 170, osm())
    xplane(tmp_path, monkeypatch, "")
    ACOV.cover_boxes(tile_at(-46, 170))
    assert UI.red_flag
