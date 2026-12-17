"""The sea inside an airport cover keeps the zone's texture (#213).

A cover is a square of whole cover_zl textures (BVI's at Anegada about
8 x 9 km), often another capture than the ZL16 around it. Over the clear
shallow water sea_bathymetry gives, its straight edges showed across the
reef; the sea triangles now take the texture around the cover.
"""
import pickle
import types

import pytest
from shapely.geometry import box


@pytest.fixture
def DSF():
    import O4_DSF_Utils
    return O4_DSF_Utils


def make_tile(tmp_path, cover="True", cover_sea=False, zones=()):
    tile = types.SimpleNamespace(
        lat=18, lon=-65, zone_list=list(zones), default_zl=16,
        default_website="GO2", mesh_zl=18, build_dir=str(tmp_path),
        cover_airports_with_highres=cover, cover_extent=1.0, cover_zl=18,
        cover_sea=cover_sea)
    # Auguste George airport, Anegada, in the tile's own coordinates
    airports = {"TUPA": {"boundary": box(0.668, 0.725, 0.674, 0.729),
                         "key_type": "icao"}}
    import O4_File_Names as FNAMES
    with open(FNAMES.apt_file(tile), "wb") as f:
        pickle.dump(airports, f)
    return tile


def zls(dico):
    return {v[2] for v in dico.values()}


def test_cover_raises_the_land_dico(DSF, tmp_path):
    tile = make_tile(tmp_path)
    assert zls(DSF.zone_list_to_ortho_dico(tile)) == {16, 18}


def test_sea_dico_has_no_cover(DSF, tmp_path):
    tile = make_tile(tmp_path)
    land = DSF.zone_list_to_ortho_dico(tile)
    sea = DSF.sea_ortho_dico(tile, land)
    assert zls(sea) == {16}
    assert sea.keys() == land.keys()
    # outside the cover both agree
    for (k, v) in land.items():
        if v[2] == 16:
            assert sea[k] == v


def test_cover_sea_keeps_the_old_behaviour(DSF, tmp_path):
    tile = make_tile(tmp_path, cover_sea=True)
    land = DSF.zone_list_to_ortho_dico(tile)
    assert DSF.sea_ortho_dico(tile, land) is land


@pytest.mark.parametrize("cover", ["False", "Existing"])
def test_without_a_computed_cover_nothing_changes(DSF, tmp_path, cover):
    tile = make_tile(tmp_path, cover=cover)
    (tmp_path / "textures").mkdir()
    land = DSF.zone_list_to_ortho_dico(tile)
    assert DSF.sea_ortho_dico(tile, land) is land


def test_a_zone_over_the_sea_stays(DSF, tmp_path):
    # a user zone is deliberate: its sea keeps the zone's level
    ring = [18.70, -64.36, 18.70, -64.30, 18.76, -64.30, 18.76, -64.36,
            18.70, -64.36]
    tile = make_tile(tmp_path, zones=[(ring, 17, "BI")])
    land = DSF.zone_list_to_ortho_dico(tile)
    sea = DSF.sea_ortho_dico(tile, land)
    assert (17, "BI") in {(v[2], v[3]) for v in sea.values()}
    assert 18 not in zls(sea)
