"""A partly white texture is deleted where it was written, also for a
provider filing by code and a combined provider's DDS (#249)."""
import types

import O4_Tile_Utils as TILE


def test_code_filed_jpg_and_combined_dds_are_deleted(tmp_path, monkeypatch):
    monkeypatch.setattr(TILE.UI, "lvprint", lambda *a, **k: None)
    build = tmp_path / "zOrtho4XP_+55+012"
    (build / "textures").mkdir(parents=True)
    dds = build / "textures" / "35248_17616_DFA16.dds"
    dds.write_bytes(b"dds")
    code_dir = tmp_path / "Orthophotos" / "DF" / "16"
    code_dir.mkdir(parents=True)
    jpg = code_dir / "35248_17616_DF16.jpg"
    jpg.write_bytes(b"jpg")
    keep = code_dir / "35264_17616_DF16.jpg"
    keep.write_bytes(b"jpg")
    tile = types.SimpleNamespace(lat=55, lon=12, build_dir=str(build))
    monkeypatch.setattr(TILE.FNAMES, "Imagery_dir",
                        str(tmp_path / "Orthophotos"))
    TILE._delete_white_files(tile, ["35248_17616_DF16.jpg"], [str(jpg)],
                             ["35248_17616_DFA16.dds"])
    assert not jpg.exists() and not dds.exists()
    assert keep.exists()


def test_old_call_still_works(tmp_path, monkeypatch):
    monkeypatch.setattr(TILE.UI, "lvprint", lambda *a, **k: None)
    monkeypatch.setattr(TILE.FNAMES, "Imagery_dir", str(tmp_path / "O"))
    tile = types.SimpleNamespace(lat=55, lon=12, build_dir=str(tmp_path))
    TILE._delete_white_files(tile, ["x.jpg"])


def test_neighbour_dds_of_missing_and_white_textures_go(tmp_path, monkeypatch):
    # #253: the 8 around a missing (attrs) or white (name) texture were
    # converted without it; their DDS go, the others stay
    import O4_File_Names as FNAMES
    monkeypatch.setattr(TILE.UI, "lvprint", lambda *a, **k: None)
    tex = tmp_path / "textures"
    tex.mkdir()

    def dds(x, y, code="GO2"):
        p = tex / FNAMES.dds_file_name_from_attributes(x, y, 16, code)
        p.write_bytes(b"d")
        return p
    around = [dds(1000 + dx, 2000 + dy) for dx in (-16, 0, 16)
              for dy in (-16, 0, 16) if (dx, dy) != (0, 0)]
    far = dds(1064, 2000)
    other = dds(1016, 2000, "Arc")
    tile = types.SimpleNamespace(build_dir=str(tmp_path))
    assert TILE._delete_neighbour_dds(tile, [(1000, 2000, 16, "GO2")]) == 8
    assert not any(p.exists() for p in around)
    assert far.exists() and other.exists()
    # a white JPG's name gives the same
    again = [dds(1064 + 16, 2000)]
    white = FNAMES.jpeg_file_name_from_attributes(1064, 2000, 16, "GO2")
    assert TILE._delete_neighbour_dds(tile, [], [white]) == 1
    assert not again[0].exists()


def test_unreadable_lake_file_warns(tmp_path, monkeypatch):
    # #256: absent (older step 1) stays quiet, unreadable warns
    import O4_Vector_Utils as VECT
    said = []
    monkeypatch.setattr(VECT.UI, "lvprint", lambda *a, **k: said.append(a))
    assert VECT.read_lake_levels(str(tmp_path / "none.json")) == []
    assert not said
    bad = tmp_path / "cut.json"
    bad.write_text("[[12.0, \"0103", encoding="utf-8")
    assert VECT.read_lake_levels(str(bad)) == []
    assert said and "WARNING" in said[0][1]
